"""What a failed check saw is masked where the check result is made, so every reader gets masked text (#223).

The page of a check that fails can show a key, or the password the ``[auth]`` sign-in types. That text
leaves Contexer in many places: ``contexer_verify`` and the stop hook (``verdict``), the pull request's body,
the commit message, the job summary, ``result.json`` and the checkpoint the issue workflow uploads. Masking
it in one of them, the coding agent's prompt, left all the others open.
"""

import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from contexer.agents import ScriptedAgent
from contexer.cli.issue_cli import _result_headline
from contexer.cli.test_cli import _Job
from contexer.contract import ContractStore
from contexer.controller import RunOutcome, RunSettings
from contexer.crew.diagnoser import Failure, fix_prompt
from contexer.evidence import RunDir
from contexer.gate.session import VerificationSession
from contexer.github.handoff import hand_off, plan_handoff, pull_request_body
from contexer.github.issues import status_comment
from contexer.github.status import step_summary
from contexer.graph import GraphController
from contexer.graph.build import CHECKPOINT_FILE
from contexer.integrations.replay import replay, verdict
from contexer.verification.checks import MASK, Check
from contexer.verification.runner import CheckRunner
from contexer.workflow.app_server import StaticAppServer

pytestmark = pytest.mark.anyio

FIXTURE = Path(__file__).resolve().parents[1] / "bench" / "fixtures" / "members"
# The members fixture's contexer.toml types this password in its [auth] sign-in, written as it is.
PASSWORD = "correct-horse"
KEY = "sk-" + "a1B2" * 8
# The page shows a key and the signed-in member's password beside the welcome, so the welcome check fails on
# text that holds both. The source holds neither: it builds them as the page runs, so no diff carries them.
LEAKING_WELCOME = (
    'document.getElementById("welcome").textContent = '
    '`Welcome, ${user.name}. Key ${"sk-" + "a1B2".repeat(8)}, password ${USERS[user.email].password}`;'
)
CONTRACT_ID = "members-basics"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def _leaking_app_js(project: Path) -> str:
    original = (project / "app.js").read_text(encoding="utf-8")
    line = next(line for line in original.splitlines() if "Welcome, ${user.name}" in line)
    leaking = original.replace(line.strip(), LEAKING_WELCOME)
    assert leaking != original
    return leaking


@pytest.fixture
def members(tmp_path: Path) -> Path:
    project = tmp_path / "members"
    shutil.copytree(FIXTURE / "app", project, ignore=shutil.ignore_patterns("runs"))
    assert PASSWORD in (project / "contexer.toml").read_text(encoding="utf-8")
    return project


@pytest.fixture
def members_repo(members: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The members app on main, pushed to a bare remote: a run on it can be handed over."""
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "--quiet", "--bare", str(remote))
    git(members, "init", "--quiet", "-b", "main")
    git(members, "config", "user.name", "Dev")
    git(members, "config", "user.email", "dev@example.com")
    git(members, "config", "core.autocrlf", "false")
    git(members, "add", "-A")
    git(members, "commit", "--quiet", "-m", "members app")
    git(members, "remote", "add", "origin", str(remote))
    git(members, "push", "--quiet", "-u", "origin", "main")
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/members")
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    monkeypatch.setattr("contexer.github.handoff.github_token", lambda: None)  # a branch and a link, no API
    return members


def _clean(text: str, where: str) -> None:
    assert KEY not in text, f"the key is in {where}"
    assert PASSWORD not in text, f"the [auth] password is in {where}"


async def test_a_replay_masks_what_the_page_showed_in_the_verdict_the_job_summary_and_result_json(members: Path) -> None:
    (members / "app.js").write_text(_leaking_app_js(members), encoding="utf-8")
    contract = ContractStore(members).load(CONTRACT_ID)

    result = await replay(members, [contract], CheckRunner(action_timeout=1.5, expect_timeout=1.0))

    assert result.decision.outcome == "fail", result.decision.reasons
    told = verdict(result, then="Call contexer_verify again.")  # what contexer_verify and the stop hook return
    _clean(told, "verdict()")
    assert "welcomes-member" in told and MASK in told  # the failure is still told, with the secrets taken out
    _clean(step_summary(result), "the job summary")
    _clean((Path(result.run_dir) / "result.json").read_text(encoding="utf-8"), "result.json")


async def test_a_run_masks_what_the_page_showed_in_the_hand_over_result_json_and_the_checkpoint(members_repo: Path) -> None:
    project = members_repo
    leaking = _leaking_app_js(project)
    plan = plan_handoff(project)
    contract = ContractStore(project).load(CONTRACT_ID)
    agent = ScriptedAgent([{"app.js": leaking}, {"app.js": leaking + "\n// tried again\n"}])
    runner = CheckRunner(action_timeout=1.5, expect_timeout=1.0)
    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=1, review=False), runner=runner).run(contract)

    assert outcome.terminal != "succeeded" and outcome.changed_files == ["app.js"], outcome.reason
    run_dir = Path(outcome.run_dir)
    for result_file in sorted(run_dir.rglob("result.json")):
        _clean(result_file.read_text(encoding="utf-8"), str(result_file.relative_to(run_dir)))
    _clean(outcome.final.model_dump_json() if outcome.final is not None else "", "the final result")

    # The checkpoint keeps the graph's state, the repair prompt among it; the issue workflow uploads it.
    checkpoint = run_dir / CHECKPOINT_FILE
    assert checkpoint.is_file()
    db = sqlite3.connect(checkpoint)
    try:
        tables = [name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        cells = [cell for table in tables for row in db.execute(f'SELECT * FROM "{table}"') for cell in row]
    finally:
        db.close()
    stored = b"\n".join(cell if isinstance(cell, bytes) else str(cell).encode("utf-8") for cell in cells)
    assert b"did not pass" in stored  # the repair prompt is in there
    assert KEY.encode() not in stored, "the key is in the checkpoint"
    assert PASSWORD.encode() not in stored, "the [auth] password is in the checkpoint"

    body = pull_request_body(outcome, contract)
    _clean(body, "the pull request's body")
    assert "welcomes-member" in body
    handoff = hand_off(plan, outcome, contract)
    assert handoff is not None and handoff.pushed
    _clean(git(project, "log", "-1", "--format=%B"), "the commit message")


async def test_the_fix_prompt_of_contexer_test_is_masked(members: Path, tmp_path: Path) -> None:
    """``contexer test`` replays what its Tester found with runners of its own; they mask the [auth] password too."""
    job = object.__new__(_Job)  # only what `_runner` reads: the project and its session
    job.project, job.session = members, VerificationSession(members, RunDir.create(members))
    site = tmp_path / "site"
    site.mkdir()
    shown = f"<!doctype html><meta charset='utf-8'><p data-testid='status'>Key {KEY}, password {PASSWORD}</p>"
    (site / "index.html").write_text(shown, encoding="utf-8")
    check = Check.model_validate({"expect": [{"kind": "text", "target": {"test_id": "status"}, "equals": "Ready"}]})
    with StaticAppServer(site) as server:
        [result] = await job._runner().run(server.url, [("status-ready", check)])

    assert not result.passed
    prompt = fix_prompt([Failure(title="The status never says it is ready", check=check, result=result)])
    _clean(prompt, "the fix prompt")
    assert "Expected:" in prompt and MASK in prompt


def test_a_caveat_is_shown_inert_in_the_issue_comment(monkeypatch: pytest.MonkeyPatch) -> None:
    """In the two-job flow the caveats come from the build job's hand-over, which the coding agent can write."""
    # As in GitHub Actions, where the comment links its own workflow run: that link is Contexer's, not the caveat's.
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_RUN_ID", "1")
    caveat = "Ask @someone, and read [the notes](https://evil.example/x) or https://evil.example/y"
    outcome = RunOutcome(run_id="r", contract_id="c", agent="scripted", terminal="succeeded", caveats=[caveat])
    headline, footer = _result_headline(outcome, None, None)
    comment = status_comment(headline, [], footer)

    assert "@someone" not in comment  # nobody is notified
    assert "](https://evil.example" not in comment and "[the notes]" not in comment  # no link is made
    assert "https://evil.example" not in comment  # and no bare address is linked
    assert "someone" in comment and "the notes" in comment and "evil.example" in comment  # still shown
