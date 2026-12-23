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
TEMPLATES = [".env.example", ".env.sample", ".env.production.example", ".env.template"]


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
    assert name in line and "not put back" in line  # a revert does not undo it, so the person has to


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


@pytest.mark.parametrize("name", [".npmrc", "certs/deploy.pfx", "prod.env"])
def test_the_scan_before_a_push_knows_the_same_files(name: str) -> None:
    """The agent has a shell: it can commit such a file itself, and what it committed is scanned, not taken out."""
    diff = f"diff --git a/{name} b/{name}\nnew file mode 100644\n--- /dev/null\n+++ b/{name}\n@@ -0,0 +1 @@\n+{MARK}\n"
    assert [(n.category, n.severity) for n in prescan(diff)] == [("security", "high")]
