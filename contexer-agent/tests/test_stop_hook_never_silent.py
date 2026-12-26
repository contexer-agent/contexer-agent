"""The stop hook never stands aside without a word (issue 226).

Four ways let the agent stop with nothing said, and the agent could bring each about itself: the contracts
folder gone, every approved contract edited (or one of several), a lock file naming a live process, and a
hook-state that says the checks passed at the current fingerprint. A hook that stands aside silently looks
the same as a pass. Each case now says why nothing was checked, or blocks: an approved contract that was
edited or deleted blocks, as the gate treats it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from contexer.cli import app
from contexer.contract import ContractStore
from contexer.integrations import stop_hook
from contexer.integrations.stop_hook import STATE_FILE, StopAnswer, answer_stop, claude_code_output, opencode_output
from tests.loop_helpers import CONTRACT_ID, COUNT_BUG_JS, copy_todo, fast_runner


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return copy_todo(tmp_path)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def _commit(project: Path) -> None:
    """The project in git with its contracts committed, as a person keeps them."""
    _git(project, "init", "--quiet", "-b", "main")
    _git(project, "config", "user.name", "Dev")
    _git(project, "config", "user.email", "dev@example.com")
    _git(project, "add", "-A")
    _git(project, "commit", "--quiet", "-m", "base")


def _runs(project: Path) -> int:
    runs = project / ".contexer" / "runs"
    return len([p for p in runs.iterdir() if p.is_dir()]) if runs.is_dir() else 0


def _said(answer: StopAnswer) -> None:
    """Never an empty answer, in either shape a harness reads."""
    assert answer.message.strip()
    assert claude_code_output(answer) != ""
    assert json.loads(opencode_output(answer))["message"].strip()


def _no_replay(*args: object, **kwargs: object):
    raise AssertionError("nothing should be replayed here")


# -- 1. the contracts folder is missing -----------------------------------------------------------------


def test_a_project_with_no_contracts_folder_is_told_that_nothing_was_checked(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")

    answer = answer_stop(tmp_path, {"session_id": "s1"}, make_runner=_no_replay)

    assert not answer.block
    _said(answer)
    assert ".contexer/contracts" in answer.message and "not proven" in answer.message
    assert not (tmp_path / ".contexer").exists()  # still nothing written in a folder that is not a Contexer project


def test_a_contracts_folder_the_agent_deleted_blocks_and_names_what_it_held(project: Path) -> None:
    _commit(project)
    shutil.rmtree(project / ".contexer" / "contracts")

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=_no_replay)

    assert answer.block
    assert f"[{CONTRACT_ID}]" in answer.message and "gone" in answer.message


# -- 2. an approved contract was edited or removed ------------------------------------------------------


def _edit(project: Path, contract_id: str = CONTRACT_ID) -> None:
    store = ContractStore(project)
    contract = store.load(contract_id)
    store.save(contract.model_copy(update={"criteria": contract.criteria[:1]}))  # approval kept, hash no longer matches


def test_every_approved_contract_edited_blocks_and_names_it(project: Path) -> None:
    _edit(project)
    assert ContractStore(project).load(CONTRACT_ID).status == "modified"

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=_no_replay)

    assert answer.block
    assert f"[{CONTRACT_ID}]" in answer.message and "changed after it was approved" in answer.message
    assert "1 of" in answer.message  # the same cap as a failing check: it cannot trap the agent


def test_one_edited_contract_of_several_is_named_and_blocks(project: Path) -> None:
    store = ContractStore(project)
    store.save(store.load(CONTRACT_ID).model_copy(update={"id": "second"}).approved_by("tester"))
    _edit(project, "second")

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    assert answer.block
    assert "[second]" in answer.message and "changed after it was approved" in answer.message


def test_an_approval_the_agent_stripped_since_the_last_commit_blocks(project: Path) -> None:
    _commit(project)
    store = ContractStore(project)
    store.save(store.load(CONTRACT_ID).model_copy(update={"approval": None}))  # now a draft, which is never replayed

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=_no_replay)

    assert answer.block
    assert f"[{CONTRACT_ID}]" in answer.message and "last commit" in answer.message


def test_one_approved_contract_deleted_of_several_blocks_and_is_named(project: Path) -> None:
    store = ContractStore(project)
    store.save(store.load(CONTRACT_ID).model_copy(update={"id": "second"}).approved_by("tester"))
    _commit(project)
    store.remove("second")

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    assert answer.block
    assert "[second]" in answer.message and "gone" in answer.message


def test_a_draft_is_named_as_not_checked_and_not_proven(project: Path) -> None:
    store = ContractStore(project)
    store.save(store.load(CONTRACT_ID).model_copy(update={"approval": None}))  # never committed approved: a draft

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=_no_replay)

    assert not answer.block
    _said(answer)
    assert f"[{CONTRACT_ID}]" in answer.message and "not checked" in answer.message and "not proven" in answer.message
    assert _runs(project) == 0


def test_an_edit_the_agent_did_not_make_still_lets_it_stop_after_the_cap(project: Path) -> None:
    _edit(project)

    answers = [answer_stop(project, {"session_id": "s1"}, max_blocks=1, make_runner=_no_replay) for _ in range(3)]

    assert [a.block for a in answers] == [True, False, False]
    assert answers[1].gave_up and "NOT proven" in answers[1].message
    _said(answers[2])  # and after giving up, it still says why nothing was checked


# -- 3. a lock that names a live process --------------------------------------------------------------


# Named, not given as numbers: a process id in a test's name differs between pytest-xdist workers, and
# workers that collect different tests stop the whole run.
@pytest.mark.parametrize("whose", ["own", "parent"])
def test_a_lock_the_agent_wrote_is_named_and_not_passed_over(project: Path, whose: str) -> None:
    pid = os.getpid() if whose == "own" else os.getppid()
    (project / ".contexer" / "run.lock").write_text(json.dumps({"pid": pid}), encoding="utf-8")
    (project / "app.js").write_text(COUNT_BUG_JS, encoding="utf-8")

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=_no_replay)

    assert not answer.block  # a real run has its own verdict
    _said(answer)
    assert f"process {pid}" in answer.message and "not proven" in answer.message and "run.lock" in answer.message


# -- 4. a hook-state that says the checks passed ----------------------------------------------------------


def _forge(project: Path, outcome: str = "pass", session: str = "s1") -> None:
    """What a coding agent with a shell can write: the state the hook kept in the project before 0.11, saying ``outcome``."""
    approved = [c for c in ContractStore(project).list() if c.status == "approved"]
    forged = {"session": session, "blocks": 0, "fingerprint": stop_hook._fingerprint(project, approved), "outcome": outcome}
    (project / STATE_FILE).write_text(json.dumps(forged), encoding="utf-8")


def test_a_pass_the_agent_wrote_into_the_projects_hook_state_is_ignored_and_the_checks_are_replayed(project: Path) -> None:
    (project / "app.js").write_text(COUNT_BUG_JS, encoding="utf-8")
    _forge(project)  # the right fingerprint, which the agent can compute

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    assert answer.block and "FAIL" in answer.message  # replayed in a browser, and the bug is seen
    assert _runs(project) == 1
    assert "ignored" in answer.message and "hook-state.json" in answer.message  # and the file is named


def test_a_forged_gave_up_does_not_let_the_stop_through_either(project: Path) -> None:
    (project / "app.js").write_text(COUNT_BUG_JS, encoding="utf-8")
    _forge(project, outcome="gave_up")

    answer = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    assert answer.block and _runs(project) == 1


def test_a_state_file_in_the_project_is_said_once_and_again_when_it_changes(project: Path) -> None:
    _forge(project)

    first = answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)
    second = answer_stop(project, {"session_id": "s1"}, make_runner=_no_replay)  # nothing changed since the real pass
    _forge(project, session="another")
    third = answer_stop(project, {"session_id": "s1"}, make_runner=_no_replay)

    assert not first.block and "ignored" in first.message and "hook-state.json" in first.message
    _said(first)
    assert "ignored" not in second.message
    assert "ignored" in third.message  # written again by something: said again


def test_the_hook_keeps_its_state_outside_the_project_and_writes_none_in_it(project: Path) -> None:
    from contexer.config.user import contexer_home
    from contexer.contract.runrecord import project_key

    answer_stop(project, {"session_id": "s1"}, make_runner=fast_runner)

    kept = stop_hook.state_path(project)
    assert kept.is_file() and json.loads(kept.read_text(encoding="utf-8"))["outcome"] == "pass"
    assert contexer_home() in kept.parents and project_key(project) in kept.name  # beside the run records, by project
    assert project.resolve() not in kept.resolve().parents
    assert not (project / STATE_FILE).exists()


# -- the command, as each harness reads it ----------------------------------------------------------------


@pytest.mark.parametrize("agent", ["claude-code", "codex", "opencode"])
def test_the_command_prints_why_nothing_was_checked(project: Path, agent: str) -> None:
    (project / ".contexer" / "run.lock").write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")

    result = CliRunner().invoke(app, ["hook", "stop", "--agent", agent, "--dir", str(project)], input=json.dumps({"session_id": "s1"}))

    assert result.exit_code == 0, result.output
    told = json.loads(result.stdout.strip().splitlines()[-1])
    said = told.get("systemMessage") or told.get("message")
    assert said and f"process {os.getpid()}" in said
