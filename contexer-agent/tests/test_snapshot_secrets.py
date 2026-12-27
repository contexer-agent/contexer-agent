"""A file that holds secrets is in no snapshot, no diff and no commit, whether or not git ignores it.

The snapshots had a list of their own (four env file names) while ``secretfiles.is_secret_file`` knew more:
``.env.production``, ``.npmrc``, a key. Such a file that git did not ignore was copied into
``.contexer/shadow.git``, and once the coding agent touched it, its lines were in the run's diff: in the
Reviewer's and the Diagnoser's prompt, in ``result.json`` and ``report.html``, and in the commit of the
hand-over. Real git in temporary folders; no browser and no model.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from contexer.checkpoint.outside import changed, fingerprint, outside_line
from contexer.checkpoint.shadow import ShadowRepo
from contexer.contract.models import Contract
from contexer.contract.reading import Narrowed
from contexer.controller.models import RunOutcome
from contexer.crew.reviewer import prescan
from contexer.github.handoff import hand_off, make_patch, plan_handoff
from contexer.integrations.stop_hook import _fingerprint

MARK = "keep-me-out-7f3a"
SECRET = [
    ".env.production",
    "apps/api/.env.staging",
    ".npmrc",
    ".git-credentials",
    "prod.env",
    "certs/deploy.pem",
    "certs/server.key",
    "id_rsa",
    ".ssh/id_ed25519",
    ".NPMRC",  # on Windows and macOS this opens .npmrc
    "certs/DEPLOY.PEM",
    "keys/café [1].pem",  # git quotes the name when it prints it, and [1] is a pattern
]
TEMPLATES = [".env.example.local", ".env.d.ts", "example.env", ".env.example", ".env.sample", ".env.production.example", ".env.template"]


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


def _write(root: Path, path: str, text: str) -> None:
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_bytes(text.encode("utf-8"))


def _held(shadow: ShadowRepo) -> str:
    """Everything the snapshot repository holds, snapshots that no ref names included."""
    return shadow._git("cat-file", "--batch-all-objects", "--batch")


# -- snapshots and diffs ----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", SECRET)
def test_a_secret_file_that_git_does_not_ignore_enters_no_snapshot(tmp_path: Path, name: str) -> None:
    _write(tmp_path, "app.js", "one\n")
    _write(tmp_path, name, f"TOKEN={MARK}\n")
    shadow = ShadowRepo(tmp_path)
    before = shadow.snapshot("run/0")
    _write(tmp_path, "app.js", "two\n")
    _write(tmp_path, name, f"TOKEN={MARK}\nMORE=1\n")
    after = shadow.snapshot("run/1")

    assert shadow.changed_paths(before, after) == ["app.js"]
    assert MARK not in shadow.diff(before, after)
    assert MARK not in _held(shadow)


def test_a_secret_file_the_agent_makes_is_in_no_diff_and_a_revert_leaves_it(tmp_path: Path) -> None:
    _write(tmp_path, "app.js", "one\n")
    shadow = ShadowRepo(tmp_path)
    before = shadow.snapshot("run/0")
    _write(tmp_path, ".env.production", f"TOKEN={MARK}\n")
    _write(tmp_path, "new.js", "new\n")
    after = shadow.snapshot("run/1")

    assert shadow.changed_paths(before, after) == shadow.created_paths(before, after) == ["new.js"]
    shadow.restore(before)
    assert not (tmp_path / "new.js").exists()
    assert MARK in (tmp_path / ".env.production").read_text(encoding="utf-8")


def test_a_revert_does_not_write_over_or_bring_back_a_secret_file(tmp_path: Path) -> None:
    _write(tmp_path, "app.js", "one\n")
    _write(tmp_path, ".npmrc", "mine\n")
    shadow = ShadowRepo(tmp_path)
    before = shadow.snapshot("run/0")
    _write(tmp_path, "app.js", "two\n")
    _write(tmp_path, ".npmrc", "mine, edited since\n")
    shadow.restore(before)

    assert (tmp_path / "app.js").read_text(encoding="utf-8") == "one\n"
    assert (tmp_path / ".npmrc").read_text(encoding="utf-8") == "mine, edited since\n"


def test_an_ignore_file_cannot_bring_one_in(tmp_path: Path) -> None:
    """A project's `.gitignore` is read before the snapshot repository's own list, so `!.env` won over it."""
    _write(tmp_path, "app.js", "one\n")
    _write(tmp_path, ".gitignore", ".env*\n")
    _write(tmp_path, ".env", f"TOKEN={MARK}\n")
    _write(tmp_path, ".env.production", f"TOKEN={MARK}\n")
    shadow = ShadowRepo(tmp_path)
    before = shadow.snapshot("run/0")
    _write(tmp_path, ".gitignore", "!.env\n!.env.production\n")
    after = shadow.snapshot("run/1")

    assert shadow.changed_paths(before, after) == [".gitignore"]
    assert MARK not in _held(shadow)
    shadow.restore(before)
    assert (tmp_path / ".env").is_file() and (tmp_path / ".env.production").is_file()


@pytest.mark.parametrize("name", TEMPLATES)
def test_a_template_is_snapshotted_and_reverted_like_any_file(tmp_path: Path, name: str) -> None:
    _write(tmp_path, name, "TOKEN=\n")
    shadow = ShadowRepo(tmp_path)
    before = shadow.snapshot("run/0")
    _write(tmp_path, name, "TOKEN=\nREGION=\n")
    after = shadow.snapshot("run/1")

    assert shadow.changed_paths(before, after) == [name] and "+REGION=" in shadow.diff(before, after)
    shadow.restore(before)
    assert (tmp_path / name).read_text(encoding="utf-8") == "TOKEN=\n"


def test_a_folder_with_a_name_like_a_key_keeps_its_files(tmp_path: Path) -> None:
    _write(tmp_path, "id_service/app.js", "one\n")
    shadow = ShadowRepo(tmp_path)
    before = shadow.snapshot("run/0")
    _write(tmp_path, "id_service/app.js", "two\n")
    assert shadow.changed_paths(before, shadow.snapshot("run/1")) == ["id_service/app.js"]


def test_one_that_is_in_the_persons_own_git_stays_out_too_and_their_index_is_untouched(tmp_path: Path) -> None:
    git(tmp_path, "init", "--quiet")
    _write(tmp_path, "app.js", "one\n")
    _write(tmp_path, ".npmrc", f"token={MARK}\n")
    git(tmp_path, "-c", "core.autocrlf=false", "add", "-A")
    shadow = ShadowRepo(tmp_path)
    before = shadow.snapshot("run/0")
    _write(tmp_path, ".npmrc", f"token={MARK}2\n")

    assert shadow.changed_paths(before, shadow.snapshot("run/1")) == []
    assert ".npmrc" in git(tmp_path, "ls-files").splitlines()


def test_a_folder_that_a_secret_file_replaces_does_not_stop_a_snapshot_or_a_restore(tmp_path: Path) -> None:
    """No snapshot holds the secret file, so nothing is written over it: what goes back there waits until it is moved away."""
    _write(tmp_path, "app.js", "one\n")
    _write(tmp_path, "id_card/view.js", "the person's code\n")
    said: list[str] = []
    shadow = ShadowRepo(tmp_path, say=said.append)
    before = shadow.snapshot("run/0")
    (tmp_path / "id_card" / "view.js").unlink()
    (tmp_path / "id_card").rmdir()
    _write(tmp_path, "id_card", MARK)
    _write(tmp_path, "app.js", "broken\n")
    assert shadow.changed_paths(before, shadow.snapshot("run/1")) == ["app.js", "id_card/view.js"]
    shadow.restore(before)
    assert (tmp_path / "app.js").read_text(encoding="utf-8") == "one\n"
    assert (tmp_path / "id_card").read_text(encoding="utf-8") == MARK and any("id_card" in line for line in said)
    (tmp_path / "id_card").rename(tmp_path / "id_rsa")
    shadow.restore(before)
    assert (tmp_path / "id_card" / "view.js").read_text(encoding="utf-8") == "the person's code\n"
    assert MARK not in _held(shadow)


def test_one_that_changed_only_the_case_of_its_name_enters_no_snapshot(tmp_path: Path) -> None:
    _write(tmp_path, "app.js", "one\n")
    _write(tmp_path, ".NPMRC", MARK)
    shadow = ShadowRepo(tmp_path)
    _as_before(shadow, "old/0", ".NPMRC")  # the index knows it by that name
    (tmp_path / ".NPMRC").rename(tmp_path / ".npmrc")
    now = shadow.snapshot("run/0")
    assert shadow._git("ls-tree", "-r", "--name-only", now).split() == ["app.js"]


def test_a_name_that_is_a_pattern_leaves_out_no_other_file(tmp_path: Path) -> None:
    _write(tmp_path, ".env.[e]xample", MARK)
    _write(tmp_path, ".env.example", "TOKEN=\n")
    shadow = ShadowRepo(tmp_path)
    assert shadow._git("ls-tree", "-r", "--name-only", shadow.snapshot("run/0")).split() == [".env.example"]


def test_a_name_that_is_not_utf8_is_forgotten_too(tmp_path: Path) -> None:
    _write(tmp_path, "app.js", "one\n")
    shadow = ShadowRepo(tmp_path)
    shadow.snapshot("run/0")
    blob = shadow._git("hash-object", "-w", "app.js").strip()
    shadow._git("update-index", "-z", "--index-info", given=f"100644 {blob}\tcaf\udce9.pem\0", errors="surrogateescape")
    assert len(shadow._secret_paths("--cached")) == 1
    shadow._forget(shadow._secret_paths("--cached"))
    assert shadow._git("ls-files").split() == ["app.js"]


def test_a_repository_of_its_own_with_a_name_like_a_key_is_recorded_like_any_other(tmp_path: Path) -> None:
    _write(tmp_path, "app.js", "one\n")
    inner = tmp_path / "id_mod"
    _write(inner, "m.js", "one\n")
    git(inner, "init", "--quiet")
    git(inner, "add", "m.js")
    git(inner, "-c", "user.name=Dev", "-c", "user.email=dev@example.com", "commit", "--quiet", "-m", "the module")
    shadow = ShadowRepo(tmp_path)
    first, second = shadow.snapshot("run/0"), shadow.snapshot("run/1")  # git names it with a slash once, and then without
    for commit in (first, second):
        assert "160000 commit" in shadow._git("ls-tree", commit, "id_mod")


# -- a snapshot an earlier version made -------------------------------------------------------------------


def _as_before(shadow: ShadowRepo, ref: str, *secret: str) -> str:
    """A snapshot as an earlier version made it, with ``secret`` in it."""
    shadow._ensure()
    shadow._git("add", "--all", "--", ".")
    shadow._git("add", "--force", "--", *secret)
    commit = shadow._git("commit-tree", shadow._git("write-tree").strip(), "-m", "old").strip()
    shadow._git("update-ref", f"refs/contexer/{ref}", commit)
    return commit


def test_an_old_snapshot_that_holds_one_gives_it_to_no_diff_and_no_reader(tmp_path: Path) -> None:
    _write(tmp_path, "app.js", "one\n")
    _write(tmp_path, ".env.production", f"TOKEN={MARK}\n")
    shadow = ShadowRepo(tmp_path)
    old = _as_before(shadow, "run/0", ".env.production")
    _write(tmp_path, "app.js", "two\n")
    now = shadow.snapshot("run/1")

    # Taken out of the list the snapshots are made from, it would read as deleted, with every line of it.
    for a, b in ((old, now), (now, old)):
        assert shadow.changed_paths(a, b) == ["app.js"]
        assert shadow.created_paths(a, b) == []
        assert MARK not in shadow.diff(a, b)
    read = dict(shadow.texts(old))  # what is searched for a text that is gone (#355), as it is on the disk
    assert read["app.js"] == "two\n" and MARK not in "".join(read.values())
    assert shadow.read_file(old, ".env.production") is None
    assert shadow.resolve("run/0") == old  # the snapshot itself is still there, for the rest of what it holds
    assert MARK in (tmp_path / ".env.production").read_text(encoding="utf-8")  # forgotten, not deleted


def test_restoring_an_old_snapshot_leaves_the_file_as_it_is_now(tmp_path: Path) -> None:
    _write(tmp_path, "app.js", "one\n")
    _write(tmp_path, ".env.production", "TOKEN=old\n")
    _write(tmp_path, "certs/deploy.pem", "old\n")
    shadow = ShadowRepo(tmp_path)
    old = _as_before(shadow, "run/0", ".env.production", "certs/deploy.pem")
    _write(tmp_path, "app.js", "two\n")
    _write(tmp_path, ".env.production", "TOKEN=rotated by the person since\n")
    (tmp_path / "certs" / "deploy.pem").unlink()
    shadow.restore(old)

    assert (tmp_path / "app.js").read_text(encoding="utf-8") == "one\n"
    assert (tmp_path / ".env.production").read_text(encoding="utf-8") == "TOKEN=rotated by the person since\n"
    assert not (tmp_path / "certs" / "deploy.pem").exists()  # a key the person deleted does not come back


def test_once_its_runs_are_dropped_an_old_snapshot_leaves_nothing_behind(tmp_path: Path) -> None:
    _write(tmp_path, "app.js", "one\n")
    _write(tmp_path, ".env.production", f"TOKEN={MARK}\n")
    shadow = ShadowRepo(tmp_path)
    _as_before(shadow, "old/0", ".env.production")
    shadow.drop_run("old")
    shadow.collect()  # `contexer runs prune`
    assert MARK not in _held(shadow)


# -- what the person is told ------------------------------------------------------------------------------


@pytest.mark.parametrize("name", [".npmrc", "certs/deploy.pem", "prod.env", "id_rsa", ".env.production"])
def test_a_secret_file_changed_in_a_turn_is_named(tmp_path: Path, name: str) -> None:
    _write(tmp_path, name, "one\n")
    before = fingerprint(tmp_path)
    _write(tmp_path, name, "longer than it was\n")
    assert changed(before, fingerprint(tmp_path)) == [name]
    line = outside_line([name])
    assert name in line and "no snapshot, diff or commit holds them" in line  # what became of it: test_kept_secrets.py


def test_the_stop_hook_does_not_take_a_changed_secret_file_for_the_same_project(tmp_path: Path) -> None:
    _write(tmp_path, "app.js", "one\n")
    _write(tmp_path, ".env.production", "FLAG=off\n")
    before = _fingerprint(tmp_path, [])
    assert before and before == _fingerprint(tmp_path, [])
    _write(tmp_path, ".env.production", "FLAG=on, so the page differs\n")
    assert _fingerprint(tmp_path, []) != before


# -- the hand-over ----------------------------------------------------------------------------------------

CONTRACT = Contract(id="c1", goal="The page counts what is left")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in ("GITHUB_TOKEN", "GH_TOKEN", "GITHUB_ACTIONS", "GITHUB_REPOSITORY"):
        monkeypatch.delenv(name, raising=False)
    root = tmp_path / "repo"
    _write(root, "app.js", "one\n")
    _write(root, ".npmrc", "engine-strict=true\n")
    git(root, "init", "--quiet", "-b", "main")
    for setting in (("user.name", "Dev"), ("user.email", "dev@example.com"), ("core.autocrlf", "false")):
        git(root, "config", *setting)
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "-m", "the app")
    return root


def _outcome(shadow: ShadowRepo, before: str, after: str) -> RunOutcome:
    return RunOutcome(
        run_id="r1", contract_id="c1", agent="scripted", terminal="failed_checks", reason="1 refuted",
        changed_files=shadow.changed_paths(before, after), created_files=shadow.created_paths(before, after),
        diff=shadow.diff(before, after),
    )  # fmt: skip


@pytest.mark.parametrize("staged_by_the_agent", [False, True])
def test_a_hand_over_commits_no_secret_file(repo: Path, staged_by_the_agent: bool) -> None:
    plan = plan_handoff(repo)
    shadow = ShadowRepo(repo)
    before = shadow.snapshot("r1/0")
    _write(repo, "app.js", "two\n")
    _write(repo, "certs/deploy.pfx", MARK)
    _write(repo, ".npmrc", f"engine-strict=true\n//registry.example.com/:_password={MARK}\n")
    if staged_by_the_agent:
        git(repo, "add", "-A", "--", "app.js", "certs", ".npmrc")
    outcome = _outcome(shadow, before, shadow.snapshot("r1/1"))

    handoff = hand_off(plan, outcome, CONTRACT)

    assert handoff is not None
    assert git(repo, "show", "--name-only", "--format=", "HEAD").splitlines() == ["app.js"]
    assert MARK not in git(repo, "log", "-p", "--all") and MARK not in json.dumps(outcome.model_dump(mode="json"))
    assert MARK in (repo / ".npmrc").read_text(encoding="utf-8") and (repo / "certs" / "deploy.pfx").is_file()
    if staged_by_the_agent:
        assert "Not committed: .npmrc, certs/deploy.pfx" in handoff.note


def test_a_patch_for_the_other_job_holds_none_even_when_the_run_names_one(repo: Path) -> None:
    plan = plan_handoff(repo)
    _write(repo, "app.js", "two\n")
    _write(repo, "deploy.pem", MARK)
    outcome = RunOutcome(
        run_id="r1", contract_id="c1", agent="scripted", terminal="failed_checks", reason="", changed_files=["app.js", "deploy.pem"],
        created_files=["deploy.pem"],
    )  # fmt: skip
    patch = make_patch(plan, outcome, CONTRACT)
    assert patch is not None and b"app.js" in patch and b"deploy.pem" not in patch


@pytest.mark.parametrize("name", ["deploy.pem", "caf\u00e9.pem", ".npmrc"])
def test_a_patch_leaves_out_one_the_agent_committed_itself(repo: Path, name: str) -> None:
    """The patch is an artifact of the workflow: whoever can read the run can read it, also when nothing is published."""
    plan = plan_handoff(repo)
    _write(repo, "app.js", "two\n")
    _write(repo, name, f"engine-strict=true\n{MARK}\n")
    _committed_by_the_agent(repo, name)
    outcome = RunOutcome(run_id="r1", contract_id="c1", agent="scripted", terminal="failed_checks", reason="", changed_files=["app.js"])
    index = git(repo, "ls-files", "--stage")
    patch = make_patch(plan, outcome, CONTRACT)
    assert patch is not None and b"app.js" in patch and MARK.encode() not in patch and b".pem" not in patch and b".npmrc" not in patch
    assert git(repo, "ls-files", "--stage") == index  # the checkout's own index is as it was


def _committed_by_the_agent(repo: Path, *names: str) -> None:
    git(repo, "add", "-f", "--", *names)
    git(repo, "commit", "--quiet", "-m", "the agent's own")


@pytest.fixture
def remote(repo: Path) -> Path:
    bare = repo.parent / "remote.git"
    git(repo.parent, "init", "--quiet", "--bare", str(bare))
    git(repo, "remote", "add", "origin", str(bare))
    git(repo, "push", "--quiet", "origin", "main")
    return bare


@pytest.mark.parametrize("deleted_later", [False, True])
@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("certs/deploy.pfx", b"\x00\x01" + MARK.encode()),
        (".env.production", f"API_KEY={MARK}\r\n".encode("utf-16")),
        ("id_rsa", b""),
        ("certs/caf\u00e9.key", b"\x00"),
    ],
    ids=["binary", "utf-16", "empty", "not-ascii"],
)
def test_a_secret_file_the_agent_committed_is_not_pushed_whatever_is_in_it(repo: Path, remote: Path, name: str, content: bytes, deleted_later: bool) -> None:
    plan = plan_handoff(repo)
    shadow = ShadowRepo(repo)
    before = shadow.snapshot("r1/0")
    _write(repo, "app.js", "two\n")
    (repo / name).parent.mkdir(exist_ok=True)
    (repo / name).write_bytes(content)
    _committed_by_the_agent(repo, name)
    if deleted_later:
        git(repo, "rm", "--quiet", "--", name)
        git(repo, "commit", "--quiet", "-m", "gone again")

    handoff = hand_off(plan, _outcome(shadow, before, shadow.snapshot("r1/1")), CONTRACT, unproven_allowed=True)

    assert handoff is not None and not handoff.pushed
    assert "Not pushed" in handoff.note and name in handoff.note and "says it holds secrets" in handoff.note
    assert "workflow" not in handoff.note and MARK not in handoff.note
    assert git(remote, "for-each-ref", "--format=%(refname:short)") == "main"


def test_one_the_agent_committed_is_not_said_to_be_left_out_of_the_commit(repo: Path) -> None:
    """What is taken out of the commit is what is staged on top of the last one, not all since the run began."""
    plan = plan_handoff(repo)
    shadow = ShadowRepo(repo)
    before = shadow.snapshot("r1/0")
    _write(repo, "app.js", "two\n")
    _write(repo, "deploy.pem", MARK)
    _committed_by_the_agent(repo, "deploy.pem")
    handoff = hand_off(plan, _outcome(shadow, before, shadow.snapshot("r1/1")), CONTRACT)
    assert handoff is not None and "Not committed" not in handoff.note


def test_ordinary_files_with_such_names_are_handed_over(repo: Path) -> None:
    plan = plan_handoff(repo)
    shadow = ShadowRepo(repo)
    before = shadow.snapshot("r1/0")
    files = [".env.dist", "bin/id_gen", "example.env", "src/id_rsa_helper.ts"]
    for name in files:
        _write(repo, name, "x\n")
    _write(repo, "tests/cert.pem", "a fixture\n")
    outcome = _outcome(shadow, before, shadow.snapshot("r1/1"))
    outcome.outside_changes = ["tests/cert.pem"]
    handoff = hand_off(plan, outcome, CONTRACT)
    assert handoff is not None
    assert git(repo, "show", "--name-only", "--format=", "HEAD").splitlines() == files
    said = "Not committed: tests/cert.pem (left out because its name says it holds secrets; if it belongs in the repository, commit it yourself)"
    assert handoff.note.count(said) == 1 and handoff.note.count("left out") == 1


def test_the_note_does_not_say_that_a_file_is_both_left_out_and_in_a_commit(repo: Path, remote: Path) -> None:
    """The agent committed the key, then staged another version of it."""
    plan = plan_handoff(repo)
    shadow = ShadowRepo(repo)
    before = shadow.snapshot("r1/0")
    _write(repo, "app.js", "two\n")
    _write(repo, "deploy.pem", MARK)
    git(repo, "add", "--force", "--", "deploy.pem")
    git(repo, "commit", "--quiet", "-m", "the agent's own")
    _write(repo, "deploy.pem", f"{MARK} 2")
    git(repo, "add", "--force", "--", "deploy.pem")
    outcome = _outcome(shadow, before, shadow.snapshot("r1/1"))
    outcome.outside_changes = ["deploy.pem"]
    handoff = hand_off(plan, outcome, CONTRACT, unproven_allowed=True)
    assert handoff is not None and not handoff.pushed and "a commit on the branch holds deploy.pem" in handoff.note
    assert "left out" not in handoff.note and "leaves them out" not in handoff.note


def test_a_deletion_that_a_later_commit_takes_back_is_not_said_to_be_one(repo: Path, remote: Path) -> None:
    """The note goes by what the branch changes, not by what one of its commits did."""
    _write(repo, ".env.production", MARK)
    _committed_by_the_agent(repo, ".env.production")
    git(repo, "push", "--quiet", "origin", "main")
    plan = plan_handoff(repo)
    shadow = ShadowRepo(repo)
    before = shadow.snapshot("r1/0")
    _write(repo, "app.js", "two\n")
    git(repo, "rm", "--quiet", "--", ".env.production")
    git(repo, "commit", "--quiet", "-m", "the agent removes it")
    git(repo, "revert", "--no-edit", "HEAD")
    handoff = hand_off(plan, _outcome(shadow, before, shadow.snapshot("r1/1")), CONTRACT, unproven_allowed=True)
    assert handoff is not None and "the branch deletes" not in handoff.note
    assert ".env.production" not in git(repo, "diff", "--name-only", "origin/main", handoff.branch)


def test_a_deletion_that_is_pushed_is_not_said_to_be_left_out(repo: Path, remote: Path) -> None:
    _write(repo, ".env.production", MARK)
    git(repo, "add", "--force", "--", ".env.production")
    git(repo, "commit", "--quiet", "-m", "a secret in git")
    git(repo, "push", "--quiet", "origin", "main")
    plan = plan_handoff(repo)
    shadow = ShadowRepo(repo)
    before = shadow.snapshot("r1/0")
    _write(repo, "app.js", "two\n")
    git(repo, "rm", "--quiet", "--", ".env.production")
    git(repo, "commit", "--quiet", "-m", "the agent removes it")
    outcome = _outcome(shadow, before, shadow.snapshot("r1/1"))
    outcome.terminal = "succeeded"  # the run put the file back before the checks, so it names no change of it
    handoff = hand_off(plan, outcome, CONTRACT)
    assert handoff is not None and handoff.pushed and handoff.draft  # a clean checkout has no such file
    assert "left out" not in handoff.note and "leaves them out" not in handoff.note
    assert "the branch deletes .env.production" in handoff.note
    branch = git(remote, "for-each-ref", "--format=%(refname:short)", "refs/heads/contexer")
    assert "D\t.env.production" in git(remote, "diff", "--name-status", "main", branch)


@pytest.mark.parametrize("read", [True, False], ids=["the reading was approved", "the reading is open"])
def test_a_draft_names_each_of_its_reasons(repo: Path, remote: Path, read: bool) -> None:
    """A secret file goes, and nobody said which reading of the goal is meant (#371): either one makes a draft."""
    _write(repo, ".env.production", MARK)
    git(repo, "add", "--force", "--", ".env.production")
    git(repo, "commit", "--quiet", "-m", "a secret in git")
    git(repo, "push", "--quiet", "origin", "main")
    plan = plan_handoff(repo)
    shadow = ShadowRepo(repo)
    before = shadow.snapshot("r1/0")
    _write(repo, "app.js", "two\n")
    git(repo, "rm", "--quiet", "--", ".env.production")
    git(repo, "commit", "--quiet", "-m", "the agent removes it")
    outcome = _outcome(shadow, before, shadow.snapshot("r1/1"))
    outcome.terminal = "succeeded"
    outcome.narrowed = [] if read else [Narrowed(taken="The amount can be edited", left_out="All values can be edited")]
    handoff = hand_off(plan, outcome, CONTRACT)
    assert handoff is not None and handoff.pushed and handoff.draft
    assert "the branch deletes .env.production" in handoff.note
    assert ("nobody said which reading of the goal is meant" in handoff.note) is not read


@pytest.mark.parametrize("name", [".npmrc", "certs/deploy.pfx", "prod.env"])
def test_the_scan_before_a_push_knows_the_same_files(name: str) -> None:
    """The agent has a shell: it can commit such a file itself, and what it committed is scanned, not taken out."""
    diff = f"diff --git a/{name} b/{name}\nnew file mode 100644\n--- /dev/null\n+++ b/{name}\n@@ -0,0 +1 @@\n+{MARK}\n"
    assert [(n.category, n.severity) for n in prescan(diff)] == [("security", "high")]
