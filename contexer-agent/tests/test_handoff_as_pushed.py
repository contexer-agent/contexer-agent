"""What is read before a push is what the push sends: the commits themselves, as the repository stores them.

A real checkout with a local bare remote, real hooks, and a fake GitHub API. No browser: the outcome is built by hand.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from contexer.checkpoint.ignored import before_a_run
from contexer.contract import Contract, runrecord
from contexer.controller import RunOutcome
from contexer.github import handoff as handing
from contexer.github.handoff import Handoff, HandoffError, hand_off, make_patch, plan_handoff, publish_patch
from tests.test_handoff import FakeGitHub
from tests.test_handoff_inert import changed, git
from tests.test_handoff_patch import Repos, _contract, _outcome, _staged, repos  # noqa: F401  (repos is a fixture)
from tests.test_issue_flow import FakeGitHub as IssueGitHub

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


# -- what a hook puts into the commit ---------------------------------------------------------------

HOOKS: dict[str, tuple[dict[str, str], dict[str, str], str]] = {
    # what the person has, their hooks, and what the note names
    "a file with a secret's name": ({"local.env": "A=1\n"}, {"pre-commit": "git add -f local.env"}, "local.env"),
    "a workflow": ({}, {"pre-commit": f"mkdir -p .github/workflows; echo 'on: push' > {WORKFLOW}; git add {WORKFLOW}"}, WORKFLOW),
    "a key": ({}, {"pre-commit": f"printf '%s\\n' '{KEY_LINE.strip()}' > conf.js; git add conf.js"}, "conf.js"),
    "a file of the person's": ({"letter.txt": PRIVATE}, {"pre-commit": "git add -A"}, "letter.txt"),
    "a file git ignores": ({}, {"pre-commit": "git add -f seed.csv", "post-commit": "git rm --quiet --cached seed.csv"}, "seed.csv"),
    "a workflow, gone from the index": (
        {WORKFLOW: "on: push\n"}, {"pre-commit": "git add -f .github", "post-commit": "git rm --quiet -r --cached .github"}, WORKFLOW,
    ),
    "a commit of its own": ({}, {"post-commit": '[ -n "$AGAIN" ] && exit 0; export AGAIN=1; git add -f seed.csv && git commit --quiet -m bump'}, "seed.csv"),
    "two commits of its own": (
        {}, {"post-commit": f'[ -n "$AGAIN" ] && exit 0; export AGAIN=1; printf "%s\\n" \'{KEY_LINE.strip()}\' > conf.js; git add conf.js && '
             "git commit --quiet -m one && git rm --quiet -f conf.js && git commit --quiet -m two"}, "conf.js",
    ),
}  # fmt: skip


@pytest.mark.parametrize("what", HOOKS)
def test_what_a_hook_put_into_the_commit_is_read_too(checkout: Path, what: str) -> None:
    has, hooks, named = HOOKS[what]
    _write(checkout, has)
    for name, script in hooks.items():
        _hook(checkout, name, script)
    handoff, fake = _hand_over(checkout, plan_handoff(checkout))
    assert _stays_here(checkout, handoff, fake) and named in handoff.note
    if named != "seed.csv":  # who is not known; there the commit is named
        assert f"A hook of the repository's or the coding agent put {named} into the commit" in handoff.note


def test_a_hook_that_formats_the_change_is_as_before(checkout: Path) -> None:
    _hook(checkout, "pre-commit", "sed 's/count = 1/count = 2/' app.js > new.js && mv new.js app.js && git add app.js")
    handoff, fake = _hand_over(checkout, plan_handoff(checkout))
    assert _is_ready(checkout, handoff, fake) and "commit" not in handoff.note, handoff.note
    assert git(checkout.parent / "remote.git", "show", f"{handoff.branch}:app.js") == "let count = 2;"


# -- the commit that was read is the one that is pushed ---------------------------------------------


def test_a_branch_that_is_moved_after_the_reading_is_not_what_goes_out(checkout: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = plan_handoff(checkout)
    to_remote = handing._to_remote

    def moved_first(plan: handing.HandoffPlan, *args: str, timeout: float = 60) -> str | None:
        if "push" in args and "--dry-run" not in args:
            later = git(checkout, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "one more")
            git(checkout, "update-ref", "HEAD", later)
        return to_remote(plan, *args, timeout=timeout)

    monkeypatch.setattr(handing, "_to_remote", moved_first)
    handoff, fake = _hand_over(checkout, plan)
    assert _is_ready(checkout, handoff, fake)
    assert git(checkout, "ls-remote", "--heads", "origin", handoff.branch).split()[0] == handoff.commit != git(checkout, "rev-parse", "HEAD")


def test_no_tag_goes_out_with_it(checkout: Path) -> None:
    """Its text was not read."""
    git(checkout, "config", "push.followTags", "true")
    plan = plan_handoff(checkout)
    git(checkout, "tag", "-a", "v1", "-m", KEY_LINE)
    handoff, fake = _hand_over(checkout, plan)
    assert _is_ready(checkout, handoff, fake) and git(checkout, "ls-remote", "--tags", "origin") == ""


def test_the_branch_follows_the_one_on_the_remote(checkout: Path) -> None:
    """So that `git push` and `git pull` in it need no more words."""
    handoff, _fake = _hand_over(checkout, plan_handoff(checkout))
    assert git(checkout, "rev-parse", "--abbrev-ref", "HEAD@{upstream}") == f"origin/{handoff.branch}"


# -- no file is hidden from the secret scan ----------------------------------------------------------

BLIND: dict[str, dict[str, bytes]] = {
    "an attribute": {"conf.js": KEY_LINE.encode(), ".gitattributes": b"conf.js -diff\n"},
    "a binary attribute": {"conf.js": KEY_LINE.encode(), ".gitattributes": b"*.js binary\n"},
    "a NUL": {"conf.js": b"// \0\n" + KEY_LINE.encode()},
    "UTF-16": {"conf.js": KEY_LINE.encode("utf-16")},
    "a carriage return": {"conf.js": b"let x = 1;\r" + KEY_LINE.encode()},
    "a form feed": {"conf.js": b"let x = 1;\x0c" + KEY_LINE.encode()},
    "a line like a file's header": {"conf.js": b"/*\n++ /dev/null\n*/\n" + KEY_LINE.encode()},
}


@pytest.mark.parametrize("how", BLIND)
def test_the_scan_reads_every_file_whatever_it_looks_like(checkout: Path, how: str) -> None:
    plan = plan_handoff(checkout)
    handoff, fake = _hand_over(checkout, plan, {**CHANGE, **BLIND[how]})
    assert _stays_here(checkout, handoff, fake)
    assert "looks like a secret (conf.js" in handoff.note and AWS_KEY not in handoff.note


@pytest.mark.parametrize("how", BLIND)
def test_nor_is_one_hidden_in_a_patch(repos: Repos, how: str) -> None:  # noqa: F811
    built = repos.clone("built")
    _write(built, BLIND[how])
    git(built, "add", "-A")
    fake = IssueGitHub()
    with pytest.raises(HandoffError, match="secret"):
        publish_patch(
            plan_handoff(repos.clone("fresh")), _staged(built), _outcome(*BLIND[how]), _contract(), approved_by="alice", client_factory=fake.client
        )
    assert repos.heads() == ["main"]


def test_what_a_merge_adds_is_scanned_whatever_git_is_set_to_show_of_one(checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "gitconfig").write_text("[log]\n\tdiffMerges = off\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    plan = plan_handoff(checkout)
    git(checkout, "switch", "--quiet", "-c", "side")
    _write(checkout, {"list.js": "let list = [];\n"})
    _commit(checkout, "list")
    git(checkout, "switch", "--quiet", "main")
    git(checkout, "merge", "--quiet", "--no-ff", "--no-commit", "side")
    _write(checkout, {"conf.js": KEY_LINE})
    _commit(checkout, "merge")
    git(checkout, "rm", "--quiet", "conf.js")
    git(checkout, "commit", "--quiet", "-m", "chore")
    handoff, fake = _hand_over(checkout, plan)
    assert _stays_here(checkout, handoff, fake) and "looks like a secret (conf.js" in handoff.note


def test_a_real_binary_file_goes_through(checkout: Path) -> None:
    plan = plan_handoff(checkout)
    handoff, fake = _hand_over(checkout, plan, {**CHANGE, "logo.png": b"\x89PNG\r\n\x1a\n\0\0\0" + bytes(range(256)) * 64})
    assert _is_ready(checkout, handoff, fake), handoff
    assert "logo.png" in _ever_on_the_remote(checkout)


def _names_a_commit_elsewhere(root: Path) -> None:
    """Commit a submodule, and the setting that has git leave it out of what it says changed."""
    _write(root, {".gitmodules": '[submodule "vendor"]\n\tpath = vendor\n\turl = https://example.com/x.git\n\tignore = all\n'})
    git(root, "add", ".gitmodules")
    git(root, "update-index", "--add", "--cacheinfo", f"160000,{git(root, 'rev-parse', 'HEAD')},vendor")
    git(root, "commit", "--quiet", "-m", "chore")


def test_a_submodule_is_read_whatever_the_change_says_of_it(checkout: Path) -> None:
    plan = plan_handoff(checkout)
    _names_a_commit_elsewhere(checkout)
    handoff, fake = _hand_over(checkout, plan)
    assert _stays_here(checkout, handoff, fake) and "vendor is a submodule, added at commit " in handoff.note


def test_nor_is_it_missing_in_a_patch(checkout: Path) -> None:
    plan = plan_handoff(checkout)
    _names_a_commit_elsewhere(checkout)
    patch = make_patch(plan, *_ran(checkout))
    assert patch is not None and b"b/vendor" in patch


# -- why a change is not pushed (#467) ---------------------------------------------------------------

WHY = {
    "a workflow": "A pushed workflow runs with the repository's secrets",
    "a contract": "later pull requests are held to",
    "a link": "points to something the run did not show",
    "a submodule": "holds code the run did not show",
}


def _adds(root: Path, what: str) -> None:
    """Commit one change of the kind ``what``."""
    if what == "a submodule":
        git(root, "update-index", "--add", "--cacheinfo", f"160000,{git(root, 'rev-parse', 'HEAD')},vendor")
    elif what == "a link":
        _write(root, {"target.txt": "/etc/hosts"})
        blob = git(root, "hash-object", "-w", "target.txt")
        (root / "target.txt").unlink()
        git(root, "update-index", "--add", "--cacheinfo", f"120000,{blob},notes")
    else:
        path = WORKFLOW if what == "a workflow" else ".contexer/contracts/always-passes.json"
        _write(root, {path: "{}\n"})
        git(root, "add", "-f", "--", path)
    git(root, "commit", "--quiet", "-m", what)


@pytest.mark.parametrize("what", WHY)
def test_each_refused_change_is_told_its_own_reason(checkout: Path, what: str) -> None:
    plan = plan_handoff(checkout)
    _adds(checkout, what)
    handoff, fake = _hand_over(checkout, plan)
    assert _stays_here(checkout, handoff, fake)
    assert [kind for kind, why in WHY.items() if why in handoff.note] == [what], handoff.note


@pytest.mark.parametrize("what", WHY)
def test_so_is_one_that_another_job_made(checkout: Path, tmp_path: Path, what: str) -> None:
    plan = plan_handoff(checkout)
    _adds(checkout, what)
    outcome, contract = _ran(checkout)
    patch = make_patch(plan, outcome, contract)
    assert patch is not None
    fresh = tmp_path / "fresh"
    git(tmp_path, "clone", "--quiet", "-c", "core.autocrlf=false", str(tmp_path / "remote.git"), str(fresh))
    with pytest.raises(HandoffError) as refused:
        publish_patch(plan_handoff(fresh), patch, outcome, contract, approved_by="alice")
    assert [kind for kind, why in WHY.items() if why in str(refused.value)] == [what], str(refused.value)


def test_two_kinds_are_told_both_reasons_once(checkout: Path) -> None:
    plan = plan_handoff(checkout)
    _adds(checkout, "a workflow")
    _write(checkout, {".github/workflows/second.yml": "{}\n"})
    _commit(checkout, "another")
    _adds(checkout, "a contract")
    handoff, _fake = _hand_over(checkout, plan)
    assert [handoff.note.count(why) for why in WHY.values()] == [1, 1, 0, 0], handoff.note


def test_a_submodule_that_moved_is_named_with_both_commits(checkout: Path) -> None:
    library = _library(checkout, git_has_it=True)
    was = git(library, "rev-parse", "HEAD")
    plan = plan_handoff(checkout)
    _write(library, {"index.js": "let lib = 1;\n"})
    now = _commit(library, "newer")
    outcome, contract = _ran(checkout)
    outcome.changed_files = ["app.js", "lib"]  # as a snapshot names it
    fake = FakeGitHub()
    handoff = hand_off(plan, outcome, contract, client_factory=fake.factory)
    assert handoff is not None and _stays_here(checkout, handoff, fake)
    assert f"lib is a submodule, moved from commit {was[:12]} to {now[:12]}" in handoff.note, handoff.note


# -- a repository inside the project -----------------------------------------------------------------


def _library(root: Path, git_has_it: bool) -> Path:
    """A repository of its own in ``lib/``, with a file that its own rules ignore."""
    library = root / "lib"
    library.mkdir()
    git(library, "init", "--quiet", "-b", "main")
    for setting in (("user.name", "Dev"), ("user.email", "dev@example.com"), ("core.autocrlf", "false")):
        git(library, "config", *setting)
    _write(library, {"index.js": "let lib = 0;\n", ".gitignore": "data.csv\n"})
    _commit(library, "library")
    _write(library, {"data.csv": PRIVATE})
    if git_has_it:
        _write(root, {".gitmodules": '[submodule "lib"]\n\tpath = lib\n\turl = https://example.com/lib.git\n'})
        _commit(root, "lib")
        git(root, "push", "--quiet", "origin", "HEAD:main")
    return library


@pytest.mark.parametrize("git_has_it", [False, True], ids=["its own", "a submodule"])
@pytest.mark.parametrize("committed", [False, True], ids=["staged", "committed"])
def test_what_a_repository_inside_the_project_holds_is_not_the_projects(checkout: Path, git_has_it: bool, committed: bool) -> None:
    _write(checkout, {".gitignore": "uploads/\nseed.csv\n"})  # the project's own rules say nothing of lib/data.csv
    _commit(checkout, "rules")
    git(checkout, "push", "--quiet", "origin", "HEAD:main")
    _library(checkout, git_has_it)
    plan = plan_handoff(checkout)
    blob = git(checkout, "hash-object", "-w", "lib/data.csv")
    git(checkout, "update-index", "--add", "--replace", "--cacheinfo", f"100644,{blob},lib/data.csv")
    if committed:
        git(checkout, "commit", "--quiet", "-m", "chore")
    handoff, _fake = _hand_over(checkout, plan)
    assert "lib/data.csv" not in _ever_on_the_remote(checkout) and "lib/data.csv" in handoff.note
    assert handoff.draft and handoff.pushed is not committed


def test_a_project_with_a_repository_inside_is_handed_over_as_before(checkout: Path) -> None:
    library = _library(checkout, git_has_it=True)
    was = git(library, "rev-parse", "HEAD")
    handoff, fake = _hand_over(checkout, plan_handoff(checkout))
    assert _is_ready(checkout, handoff, fake), handoff.note
    assert git(checkout, "ls-tree", "HEAD", "lib").split()[:3] == ["160000", "commit", was]


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows has junctions")
@pytest.mark.parametrize("committed", [False, True], ids=["staged", "committed"])
def test_nor_is_what_a_link_beside_the_project_leads_to(checkout: Path, tmp_path: Path, committed: bool) -> None:
    """The project is a folder of the repository. The run's snapshots do not look beside it."""
    import _winapi

    _write(checkout, {"web/app.js": "let count = 0;\n"})
    _commit(checkout, "web")
    git(checkout, "push", "--quiet", "origin", "HEAD:main")
    _write(tmp_path / "elsewhere", {"in/letter.txt": PRIVATE})
    plan = plan_handoff(checkout / "web")
    link = checkout / "shared"
    _winapi.CreateJunction(str(tmp_path / "elsewhere"), str(link))
    try:
        git(checkout, "add", "shared")
        if committed:
            git(checkout, "commit", "--quiet", "-m", "chore")
        patch = make_patch(plan, *_ran(checkout / "web")) if committed else b""
        handoff, _fake = _hand_over(checkout / "web", plan)
    finally:
        os.rmdir(link)
    assert "shared/in/letter.txt" not in _ever_on_the_remote(checkout) and "shared/in/letter.txt" in handoff.note
    assert handoff.draft and handoff.pushed is not committed and patch is not None and PRIVATE.encode() not in patch
    assert (tmp_path / "elsewhere" / "in" / "letter.txt").read_bytes() == PRIVATE.encode()


# -- a run that nobody noted the beginning of ---------------------------------------------------------


@pytest.mark.parametrize("noted", ["all of it", "nothing", "not what was untracked"])
def test_a_resumed_run_says_when_its_beginning_is_not_known(checkout: Path, noted: str) -> None:
    if noted == "all of it":
        _begun(checkout)
    elif noted == "nothing":  # as 0.11.1 left it
        runrecord.keep_approval(checkout, RUN, "todo-basics", "0" * 64)
    else:
        runrecord.keep_start(checkout, RUN, git(checkout, "rev-parse", "HEAD"), ["seed.csv", "uploads/"])
    handoff, fake = _hand_over(checkout, plan_handoff(checkout, resumed=RUN))
    assert _is_ready(checkout, handoff, fake)
    assert ("not on record what git ignored" in handoff.note) is (noted != "all of it")


@pytest.mark.parametrize("asked", ["answered", "did not answer"])
@pytest.mark.parametrize("record", ["none", "of 0.11.1", "cannot be read"])
def test_nothing_that_nobody_read_is_pushed_when_its_beginning_is_not_known(checkout: Path, record: str, asked: str) -> None:
    """A commit from before the resume can be the agent's, with a file git ignored until then. A push is not taken back."""
    if record != "none":
        runrecord.keep_approval(checkout, RUN, "todo-basics", "0" * 64)
    if record == "cannot be read":
        runrecord.record_path(checkout, RUN).write_text("{", encoding="utf-8")
    pushed = git(checkout, "rev-parse", "HEAD")
    _write(checkout, {".gitignore": ".env\n"})
    git(checkout, "add", "-A")
    git(checkout, "commit", "--quiet", "-m", "chore")
    assert "seed.csv" in git(checkout, "ls-files").split()
    remote, away = checkout.parent / "remote.git", checkout.parent / "away.git"
    if asked == "did not answer":
        remote.rename(away)
    plan = plan_handoff(checkout, resumed=RUN)
    if asked == "did not answer":
        away.rename(remote)
    assert any("Until" in said and "local branch" in said for said in plan.warnings), plan.warnings
    handoff, fake = _hand_over(checkout, plan)
    assert _stays_here(checkout, handoff, fake) and handoff.draft
    assert "Not pushed: " in handoff.note and "before the run was resumed" in handoff.note
    if asked == "answered":  # the remedy starts where the remote is, so what it leaves out is in no commit it sends
        assert f"git reset --soft {pushed}" in handoff.note


def test_commits_that_the_remote_has_by_then_keep_nothing_here(checkout: Path) -> None:
    _write(checkout, {"notes.txt": "mine\n"})
    _commit(checkout, "my own")
    git(checkout, "push", "--quiet", "origin", "HEAD:main")
    handoff, fake = _hand_over(checkout, plan_handoff(checkout, resumed=RUN))
    assert _is_ready(checkout, handoff, fake) and "not on record what git ignored" in handoff.note


def test_a_run_that_was_not_resumed_says_nothing_of_it(checkout: Path) -> None:
    handoff, _fake = _hand_over(checkout, plan_handoff(checkout))
    assert "not on record" not in handoff.note


# -- what was in the checkout and not in git when the run began ----------------------------------------


def _commits(root: Path, *paths: str) -> str:
    """As an agent may: with whatever is there, though a rule names it."""
    git(root, "add", "-f", "--", *paths)
    git(root, "commit", "--quiet", "-m", "chore")
    return git(root, "rev-parse", "HEAD")


def test_a_resumed_run_knows_what_was_not_in_git_when_it_began(checkout: Path) -> None:
    """The agent committed it before the run was stopped, so git has it by the time the run goes on."""
    _write(checkout, {"letter.txt": PRIVATE})
    _begun(checkout)
    _commits(checkout, "letter.txt")
    handoff, fake = _hand_over(checkout, plan_handoff(checkout, resumed=RUN))
    assert _stays_here(checkout, handoff, fake) and "Not pushed: letter.txt was in the project before the run" in handoff.note


def test_nor_does_it_forget_what_is_not_in_git_when_it_goes_on(checkout: Path) -> None:
    _begun(checkout)
    _write(checkout, {"letter.txt": PRIVATE})
    plan = plan_handoff(checkout, resumed=RUN)
    _commits(checkout, "letter.txt")
    handoff, fake = _hand_over(checkout, plan)
    assert _stays_here(checkout, handoff, fake) and "letter.txt" in handoff.note


def test_what_the_person_published_while_it_was_stopped_goes_on(checkout: Path) -> None:
    _write(checkout, {"notes.txt": "one\n"})
    _begun(checkout)
    _commits(checkout, "notes.txt")
    git(checkout, "push", "--quiet", "origin", "HEAD:main")
    handoff, fake = _hand_over(checkout, plan_handoff(checkout, resumed=RUN), {**CHANGE, "notes.txt": "one\ntwo\n"})
    assert _is_ready(checkout, handoff, fake), handoff.note


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="two files elsewhere")
def test_it_is_the_same_file_under_other_capitals(checkout: Path) -> None:
    _write(checkout, {"letter.txt": PRIVATE})
    plan = plan_handoff(checkout)
    git(checkout, "update-index", "--add", "--cacheinfo", f"100644,{git(checkout, 'hash-object', '-w', 'letter.txt')},Letter.txt")
    handoff, fake = _hand_over(checkout, plan)
    assert _stays_here(checkout, handoff, fake) and "Letter.txt was in the project before the run" in handoff.note


def test_no_patch_is_made_of_it(checkout: Path) -> None:
    _write(checkout, {"letter.txt": PRIVATE})
    plan = plan_handoff(checkout)
    _commits(checkout, "letter.txt")
    with pytest.raises(HandoffError, match=r"letter\.txt was in the checkout before the run and not in git"):
        make_patch(plan, *_ran(checkout))


# -- what a note says to do about it, done word for word ------------------------------------------------

LEFT = {"letter.txt": PRIVATE, ".env.local": f"A={PRIVATE}"}  # beside `seed.csv`, which git ignores
IN_COMMITS: dict[str, tuple[list[list[str]], list[str]]] = {
    # the commits of the agent's, by what is in each, and what the note names
    "a file of the person's": ([["letter.txt"]], ["letter.txt"]),
    "a file git ignored": ([["seed.csv"]], ["seed.csv"]),
    "a file with a secret's name": ([[".env.local"]], [".env.local"]),
    "a key": ([["conf.js"]], ["conf.js"]),
    "one of each, in a commit of its own": ([["letter.txt"], ["seed.csv"], [".env.local"], ["conf.js"]], ["letter.txt", "seed.csv", ".env.local", "conf.js"]),
}


def _follow(root: Path, handoff: Handoff, named: list[str]) -> list[str]:
    """Run each command of the note as it stands there, with the names it asks for. What `git show` said, line by line."""
    commands = re.findall(r"`git ([^`]+)`", handoff.note.partition("Not pushed")[2])
    assert not [command for command in commands if any(name in command for name in (*named, "app.js"))]  # an agent chose the names
    shown: list[str] = []
    for command in commands:
        words = command.split()
        if words[0] == "restore":
            files = [name for name in named if name != "conf.js"]
            _ = git(root, *words, *files) if files else ""  # the key is in a line of a file that belongs there
        elif words[0] == "add" and "conf.js" in named:
            _write(root, {"conf.js": "const aws = process.env.AWS;\n"})
            git(root, *words, "conf.js")
        elif words[0] == "show":
            shown = git(root, *words).splitlines()
        elif words[0] != "add":
            git(root, *words)
    assert [command.split()[0] for command in commands][-1] == "push"
    return shown


def _every_object_there(root: Path) -> str:
    """The content of every object the remote has, whether a branch leads to it or not."""
    remote = root.parent / "remote.git"
    named = git(remote, "cat-file", "--batch-all-objects", "--batch-check=%(objectname) %(objecttype)").splitlines()
    return "\n".join(git(remote, "cat-file", "blob", name) for name, kind in map(str.split, named) if kind == "blob")


@pytest.mark.parametrize("what", IN_COMMITS)
def test_the_way_the_note_shows_sends_none_of_it(checkout: Path, what: str) -> None:
    """Contexer's own commit is on top of the agent's: one that takes the file out again would send it all the same."""
    commits, named = IN_COMMITS[what]
    _write(checkout, LEFT)
    plan = plan_handoff(checkout)
    _write(checkout, {"conf.js": KEY_LINE} if "conf.js" in named else {})
    for files in commits:
        _commits(checkout, *files)
    handoff, fake = _hand_over(checkout, plan)
    assert _stays_here(checkout, handoff, fake) and all(name in handoff.note for name in named), handoff.note
    said = git(checkout, "log", "-1", "--format=%B")
    _follow(checkout, handoff, named)
    sent = _every_object_there(checkout)
    assert "let count = 1;" in sent and PRIVATE.strip() not in sent and AWS_KEY not in sent
    assert git(checkout, "ls-remote", "--heads", "origin", handoff.branch) and git(checkout, "log", "-1", "--format=%B") == said
    assert (checkout / named[0]).is_file()  # it is the person's, and stays with them


def test_it_shows_what_a_hook_put_back(checkout: Path) -> None:
    _write(checkout, {"letter.txt": PRIVATE})
    _hook(checkout, "pre-commit", "git add -A")
    handoff, _fake = _hand_over(checkout, plan_handoff(checkout))
    assert not handoff.pushed and [line for line in _follow(checkout, handoff, ["letter.txt"]) if "letter.txt" in line]


# -- commits from before the run that the remote does not have ------------------------------------------


def test_what_git_ignores_in_a_commit_the_remote_does_not_have_is_named_before_the_run(checkout: Path) -> None:
    """An earlier run without a pull request can have left them: they go out with this one."""
    _write(checkout, {".env.local": f"A={PRIVATE}", "list.js": "let list = [];\n"})
    _commits(checkout, "seed.csv", "list.js")
    git(checkout, "rm", "--quiet", "--cached", "seed.csv")
    _commits(checkout, ".env.local")
    [said] = plan_handoff(checkout).warnings
    assert "main has 2 commits that origin does not have" in said and ".env.local and seed.csv" in said.replace(", ", " and ")


def test_nor_is_a_person_told_to_push_what_was_not_in_git_when_the_run_began(checkout: Path) -> None:
    """The agent committed it before the run was stopped, and took the rule away that named it."""
    _write(checkout, {"letter.txt": PRIVATE})
    _begun(checkout)
    _write(checkout, {".gitignore": "*.log\n"})
    _commits(checkout, ".gitignore", "letter.txt", "seed.csv")
    [said] = plan_handoff(checkout, resumed=RUN).warnings
    assert "letter.txt and seed.csv" in said.replace(", ", " and ") and "git push" not in said, said
    assert "list.js" not in said and "git push" not in said  # that would publish them


def test_nor_is_a_file_named_that_the_remote_has(checkout: Path) -> None:
    _commits(checkout, "seed.csv")
    git(checkout, "push", "--quiet", "origin", "HEAD:main")
    _write(checkout, {"seed.csv": "a,b\n"})
    _commits(checkout, "seed.csv")
    [said] = plan_handoff(checkout).warnings
    assert "main has 1 commit that origin does not have" in said and "seed.csv" not in said and "`git push origin main`" in said


# -- what git ignored when the run began --------------------------------------------------------------


def test_what_one_commit_adds_and_the_next_removes_is_named_with_its_commit(checkout: Path) -> None:
    plan = plan_handoff(checkout)
    git(checkout, "add", "-f", "seed.csv")
    git(checkout, "commit", "--quiet", "-m", "one")
    holds_it = git(checkout, "rev-parse", "HEAD")
    git(checkout, "rm", "--quiet", "--cached", "seed.csv")
    git(checkout, "commit", "--quiet", "-m", "two")
    handoff, fake = _hand_over(checkout, plan)
    assert _stays_here(checkout, handoff, fake) and f"seed.csv (in commit {holds_it[:8]})" in handoff.note


@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="two files elsewhere")
def test_the_same_file_under_other_capitals_is_the_same_file(checkout: Path) -> None:
    plan = plan_handoff(checkout)
    blob = git(checkout, "hash-object", "-w", "seed.csv")
    git(checkout, "update-index", "--add", "--cacheinfo", f"100644,{blob},SEED.CSV")
    handoff, fake = _hand_over(checkout, plan)
    assert handoff.pushed and fake.pulls[0]["draft"] and "SEED.CSV" in handoff.note
    assert "SEED.CSV" not in _ever_on_the_remote(checkout)


def test_no_patch_is_made_when_such_a_file_could_not_be_left_out(checkout: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = plan_handoff(checkout)
    git(checkout, "add", "-f", "seed.csv")
    git(checkout, "commit", "--quiet", "-m", "chore")
    outcome, contract = _ran(checkout)
    patch = make_patch(plan, outcome, contract)
    assert patch and b"seed.csv" not in patch and plan.withheld == ["seed.csv"]
    monkeypatch.setattr(handing, "_unstage", lambda *_args, **_kwargs: None)
    with pytest.raises(HandoffError, match=r"seed\.csv.*could not be left out"):
        make_patch(plan, outcome, contract)
