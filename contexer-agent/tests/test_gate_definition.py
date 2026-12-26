"""The merge gate compares what defines done with the pull request's base, and holds what was weakened.

A pull request carries its own contracts and its own ``contexer.toml``. An approval is a hash whoever edits
the file can recompute, and a setting can switch a check's judgement off. So the gate reads both as the base
branch holds them: a contract approved there that the pull request changed or deleted, and a changed
``[checks]``, ``[gate]``, ``[auth]`` or ``[app]``, are each named, and the gate does not pass on its own. What
allows it is a setting on the base, never the pull request's copy. A gate that cannot read the base says so
and does not pass either.

Real git, no network: the remote is a bare repository beside the checkout.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from contexer.cli import app
from contexer.contract import ContractStore
from contexer.gate import GateDecision
from contexer.gate.definition import BaseComparison, compare_with_base, held_for_base

FIXTURE = Path(__file__).resolve().parents[1] / "bench" / "fixtures" / "todo" / "app"
CONTRACT_ID = "todo-basics"
PASS = GateDecision(outcome="pass", verified=7)


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


def _commit(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", message)


def _upstream(tmp_path: Path, base_toml: str | None = None) -> tuple[Path, Path]:
    """A bare remote whose ``main`` holds the todo app and its approved contract, and the clone that made it."""
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(remote))
    dev = tmp_path / "dev"
    shutil.copytree(FIXTURE, dev, ignore=shutil.ignore_patterns("runs"))
    if base_toml is not None:
        (dev / "contexer.toml").write_text(base_toml, encoding="utf-8")
    git(dev, "init", "--quiet", "-b", "main")
    git(dev, "config", "user.name", "Dev")
    git(dev, "config", "user.email", "dev@example.com")
    _commit(dev, "base")
    git(dev, "remote", "add", "origin", remote.as_uri())
    git(dev, "push", "--quiet", "origin", "main")
    git(dev, "switch", "--quiet", "-c", "feature")
    return remote, dev


def _pull_request(tmp_path: Path, remote: Path, dev: Path) -> Path:
    """What `actions/checkout` leaves for a pull request: one commit of the branch, and no base ref."""
    _commit(dev, "the change")
    git(dev, "push", "--quiet", "--force", "origin", "feature")
    checkout = tmp_path / "checkout"
    git(tmp_path, "clone", "--quiet", "--depth", "1", "--branch", "feature", remote.as_uri(), str(checkout))
    assert git(checkout, "rev-parse", "--verify", "--quiet", "origin/main", check=False).returncode != 0  # as in Actions
    return checkout


def _weaken(project: Path) -> None:
    """Drop all but one check and approve again under the same name: the file still reads as approved."""
    store = ContractStore(project)
    contract = store.load(CONTRACT_ID)
    store.save(contract.model_copy(update={"criteria": contract.criteria[:1]}).approved_by(contract.approval.by))
    assert store.load(CONTRACT_ID).status == "approved"


def _add_contract(project: Path, contract_id: str = "todo-second") -> None:
    store = ContractStore(project)
    basics = store.load(CONTRACT_ID)
    store.save(basics.model_copy(update={"id": contract_id, "criteria": basics.criteria[:2], "approval": None}).approved_by("Dev"))


# -- the base is fetched when the checkout has none ---------------------------------------------------


def test_a_shallow_checkout_with_no_base_ref_fetches_it_and_names_the_changed_contract(tmp_path: Path) -> None:
    remote, dev = _upstream(tmp_path)
    _weaken(dev)
    checkout = _pull_request(tmp_path, remote, dev)

    compared = compare_with_base(checkout, "main")

    assert compared.readable and compared.base == "origin/main"
    assert git(checkout, "rev-parse", "--verify", "--quiet", "origin/main", check=False).returncode == 0  # fetched
    [change] = compared.changes
    assert CONTRACT_ID in change and "changed in this pull request" in change and "7 check(s)" in change and "1 now" in change
    held = held_for_base(PASS, compared)
    assert held.outcome == "needs_action" and held.exit_code == 2
    assert change in held.reasons and held.verified == 7  # what was seen stays counted


def test_fetching_the_base_does_not_make_a_whole_clone_shallow(tmp_path: Path) -> None:
    remote, dev = _upstream(tmp_path)
    _commit_change = (dev / "app.js").write_text((dev / "app.js").read_text(encoding="utf-8") + "\n// more\n", encoding="utf-8")
    assert _commit_change
    _commit(dev, "the change")
    git(dev, "update-ref", "-d", "refs/remotes/origin/main")  # a whole clone that has no base ref

    compared = compare_with_base(dev, "main")

    assert compared.readable and compared.changes == ()
    assert git(dev, "rev-parse", "--is-shallow-repository").stdout.strip() == "false"
    assert remote.is_dir()


# -- what weakens the definition of done is named, and is not a pass -----------------------------------


def test_a_deleted_contract_is_named_and_is_not_a_pass(tmp_path: Path) -> None:
    remote, dev = _upstream(tmp_path)
    _add_contract(dev)  # the pull request is not left with an empty folder
    ContractStore(dev).remove(CONTRACT_ID)
    checkout = _pull_request(tmp_path, remote, dev)

    compared = compare_with_base(checkout, "main")

    [change] = compared.changes  # the deleted one; the new one weakens nothing
    assert change.startswith(f"[{CONTRACT_ID}] was deleted in this pull request: its 7 check(s) are no longer verified.")
    assert held_for_base(PASS, compared).outcome == "needs_action"


def test_a_contract_whose_approval_was_taken_off_is_named(tmp_path: Path) -> None:
    remote, dev = _upstream(tmp_path)
    store = ContractStore(dev)
    store.save(store.load(CONTRACT_ID).model_copy(update={"approval": None}))
    checkout = _pull_request(tmp_path, remote, dev)

    [change] = compare_with_base(checkout, "main").changes

    assert CONTRACT_ID in change and "no longer approved" in change


def test_a_contract_that_can_no_longer_be_read_is_named(tmp_path: Path) -> None:
    remote, dev = _upstream(tmp_path)
    (ContractStore(dev).root / f"{CONTRACT_ID}.json").write_text("{", encoding="utf-8")
    checkout = _pull_request(tmp_path, remote, dev)

    [change] = compare_with_base(checkout, "main").changes

    assert CONTRACT_ID in change and "cannot be read" in change


def test_network_errors_switched_off_in_the_pull_request_is_named_and_is_not_a_pass(tmp_path: Path) -> None:
    remote, dev = _upstream(tmp_path)
    (dev / "contexer.toml").write_text('[checks]\nnetwork_errors = "off"\n', encoding="utf-8")
    checkout = _pull_request(tmp_path, remote, dev)

    compared = compare_with_base(checkout, "main")

    [change] = compared.changes
    assert "contexer.toml" in change and "[checks] network_errors" in change and '"off"' in change and "not set on origin/main" in change
    assert held_for_base(PASS, compared).outcome == "needs_action"


def test_each_changed_setting_that_defines_done_is_named_and_the_others_are_not(tmp_path: Path) -> None:
    base = '[app]\nstart = "npm run dev"\nport = 5173\n\n[gate]\njudged = "block"\n\n[agent]\nname = "codex"\n\n[hook]\nmax_blocks = 3\n'
    remote, dev = _upstream(tmp_path, base)
    changed = (
        '[app]\nstart = "node server.js --token hunter2"\nport = 5173\n\n[app.data]\nempty = "npm run db:empty"\n\n'
        '[gate]\njudged = "advisory"\n\n[agent]\nname = "opencode"\n\n[hook]\nmax_blocks = 0\n\n'
        '[auth]\nurl = "/login"\nsteps = [{ action = "click", target = { role = "button", name = "Sign in" } }]\n'
        'expect = [{ kind = "url", contains = "/" }]\n'
    )
    (dev / "contexer.toml").write_text(changed, encoding="utf-8")
    checkout = _pull_request(tmp_path, remote, dev)

    changes = compare_with_base(checkout, "main").changes
    said = "\n".join(changes)

    for name in ("[app] start", "[app] data.empty", "[gate] judged", "[auth] url", "[auth] steps", "[auth] expect"):
        assert any(name in change for change in changes), name
    assert "port" not in said  # unchanged
    assert "[agent]" not in said and "[hook]" not in said  # they do not decide what the gate proves
    assert '"block"' in said and '"advisory"' in said  # a setting from a fixed list is shown
    assert "hunter2" not in said and "server.js" not in said and "db:empty" not in said  # a command or a sign-in is not


def test_a_contexer_toml_that_cannot_be_read_is_named(tmp_path: Path) -> None:
    remote, dev = _upstream(tmp_path)
    (dev / "contexer.toml").write_text("[checks\n", encoding="utf-8")
    checkout = _pull_request(tmp_path, remote, dev)

    [change] = compare_with_base(checkout, "main").changes

    assert "contexer.toml" in change and "cannot be read" in change


# -- what weakens nothing ----------------------------------------------------------------------------


def test_a_pull_request_that_adds_a_contract_or_changes_app_code_is_unaffected(tmp_path: Path) -> None:
    remote, dev = _upstream(tmp_path, '[checks]\nnetwork_errors = "own-4xx-5xx"\n')
    _add_contract(dev)
    (dev / "app.js").write_text((dev / "app.js").read_text(encoding="utf-8") + "\n// a change\n", encoding="utf-8")
    checkout = _pull_request(tmp_path, remote, dev)

    compared = compare_with_base(checkout, "main")

    assert compared.readable and compared.changes == () and not compared.blocks
    assert held_for_base(PASS, compared) == PASS
    failed = GateDecision(outcome="fail", refuted=1, reasons=["[todo-basics/count] expected 2"])
    assert held_for_base(failed, compared) == failed


def test_the_first_pull_request_that_brings_contexer_weakens_nothing(tmp_path: Path) -> None:
    remote, dev = _upstream(tmp_path)
    git(dev, "switch", "--quiet", "main")
    git(dev, "rm", "--quiet", "-r", ".contexer")
    _commit(dev, "an app with no contracts yet")
    git(dev, "push", "--quiet", "origin", "main")
    git(dev, "switch", "--quiet", "-c", "adopt")
    shutil.copytree(FIXTURE / ".contexer", dev / ".contexer")
    (dev / "contexer.toml").write_text('[app]\nstart = "npx serve -l {port}"\n', encoding="utf-8")
    _commit(dev, "adopt contexer")
    git(dev, "push", "--quiet", "origin", "adopt:feature")
    checkout = tmp_path / "checkout"
    git(tmp_path, "clone", "--quiet", "--depth", "1", "--branch", "feature", remote.as_uri(), str(checkout))

    compared = compare_with_base(checkout, "main")

    assert compared.readable and compared.changes == ()  # the base approved nothing: there is nothing to weaken


# -- only the base allows it -------------------------------------------------------------------------


def test_the_allowing_setting_in_the_pull_requests_own_copy_does_not_allow_it(tmp_path: Path) -> None:
    remote, dev = _upstream(tmp_path)
    _weaken(dev)
    (dev / "contexer.toml").write_text('[gate]\ndefinition_changes = "warn"\n', encoding="utf-8")
    checkout = _pull_request(tmp_path, remote, dev)

    compared = compare_with_base(checkout, "main")

    assert not compared.allowed and compared.blocks
    assert len(compared.changes) == 2  # the contract, and the setting itself
    assert any("[gate] definition_changes" in change for change in compared.changes)
    held = held_for_base(PASS, compared)
    assert held.outcome == "needs_action"
    assert any("on origin/main" in reason and "definition_changes" in reason for reason in held.reasons)  # how it is allowed


def test_the_setting_on_the_base_allows_it_and_the_changes_are_still_named(tmp_path: Path) -> None:
    remote, dev = _upstream(tmp_path, '[gate]\ndefinition_changes = "warn"\n')
    _weaken(dev)
    checkout = _pull_request(tmp_path, remote, dev)

    compared = compare_with_base(checkout, "main")

    assert compared.allowed and not compared.blocks
    assert len(compared.changes) == 1 and CONTRACT_ID in compared.changes[0]
    assert held_for_base(PASS, compared) == PASS


def test_the_setting_is_one_contexer_toml_knows() -> None:
    from contexer.config.project import ProjectConfig, parse_project_config

    assert ProjectConfig().gate.definition_changes == "block"
    assert parse_project_config(b'[gate]\ndefinition_changes = "warn"\n', Path("contexer.toml")).gate.definition_changes == "warn"


# -- a gate that cannot compare does not look like one that compared ------------------------------------


def test_a_base_that_cannot_be_read_is_said_and_is_not_a_pass(tmp_path: Path) -> None:
    remote, dev = _upstream(tmp_path)
    _weaken(dev)
    checkout = _pull_request(tmp_path, remote, dev)
    git(checkout, "remote", "set-url", "origin", "https://x-access-token:ghs_SECRETSECRET@localhost:1/gone.git")

    compared = compare_with_base(checkout, "main")

    assert not compared.readable and compared.blocks and compared.changes == ()
    held = held_for_base(PASS, compared)
    assert held.outcome == "needs_action"
    [reason] = held.reasons
    assert "origin/main" in reason and "did not compare" in reason and "fetch" in reason
    assert "ghs_SECRETSECRET" not in reason and "x-access-token" not in reason  # no credential of the remote is repeated


def test_a_project_that_is_not_in_git_cannot_be_compared(tmp_path: Path) -> None:
    project = tmp_path / "app"
    shutil.copytree(FIXTURE, project, ignore=shutil.ignore_patterns("runs"))

    compared = compare_with_base(project, "main")

    assert not compared.readable
    assert held_for_base(PASS, compared).outcome == "needs_action"


def test_an_error_stays_an_error() -> None:
    cannot = BaseComparison(base="origin/main", readable=False)
    error = GateDecision(outcome="error", reasons=["The app did not start."])

    held = held_for_base(error, cannot)

    assert held.outcome == "error" and held.reasons[-1] == "The app did not start." and len(held.reasons) == 2


# -- the command, as CI runs it ------------------------------------------------------------------------


def _replay(project: Path) -> tuple[int, dict]:
    result = CliRunner().invoke(app, ["replay", "--dir", str(project), "--trace", "off", "--json"])
    lines = result.stdout.strip().splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("{"))
    return result.exit_code, json.loads("\n".join(lines[start:]))


def test_replay_in_a_pull_request_holds_a_weakened_contract_whose_checks_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    remote, dev = _upstream(tmp_path)
    _weaken(dev)
    checkout = _pull_request(tmp_path, remote, dev)
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_BASE_REF", "main")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    code, data = _replay(checkout)

    assert code == 2 and data["decision"]["outcome"] == "needs_action"
    assert data["decision"]["verified"] == 1 and data["decision"]["refuted"] == 0  # every remaining check passes
    assert any(CONTRACT_ID in reason and "changed in this pull request" in reason for reason in data["decision"]["reasons"])
    [run] = sorted((checkout / ".contexer" / "runs").iterdir())
    kept = json.loads((run / "result.json").read_text(encoding="utf-8"))
    assert kept["decision"]["outcome"] == "needs_action"  # the evidence says what the exit code says
    assert "changed in this pull request" in summary.read_text(encoding="utf-8")


def test_replay_outside_a_pull_request_compares_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    remote, dev = _upstream(tmp_path)
    _weaken(dev)
    checkout = _pull_request(tmp_path, remote, dev)
    monkeypatch.delenv("GITHUB_BASE_REF", raising=False)

    code, data = _replay(checkout)

    assert code == 0 and data["decision"]["outcome"] == "pass"
    assert git(checkout, "rev-parse", "--verify", "--quiet", "origin/main", check=False).returncode != 0  # nothing was fetched
