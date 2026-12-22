"""What is published for a run that did not succeed (#310).

Seen on a live run with ``--pr --yes``: none of the goal's three checks passed in any attempt, and a draft pull
request was still opened on a public repository. Its title was the goal, cut short, with no sign of failure; its
text began with "Not done yet" and about 2,000 characters of raw failure text.

Real git and a bare remote, the fake GitHub; the results are written by hand, so only the issue flow's test
runs a browser.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import typer
from rich.console import Console
from typer.testing import CliRunner

from contexer.cli import app
from contexer.contract import Contract, ContractStore
from contexer.controller import RunOutcome
from contexer.gate import ContractOutcome, RunResult, decide
from contexer.github.handoff import hand_off, nothing_passed, own_checks, plan_handoff, pull_request_body
from contexer.github.issues import draft_comment
from contexer.verification.checks import CheckResult
from contexer.verification.models import AcceptanceCriterion, CriterionResult, VerificationResult
from tests.test_handoff import FakeGitHub, git, repo  # noqa: F401  (repo is a fixture)
from tests.test_issue_flow import BOT, _contract, github  # noqa: F401  (github is a fixture)

LONG_REASON = "The page never showed the list. " * 60  # about 2,000 characters, as the live run's was


def _row(check_id: str, verdict: str) -> CriterionResult:
    """One check's result: ``passed``, ``failed``, ``judged`` (a model's yes) or ``blocked`` (could not be checked)."""
    if verdict == "judged":
        return CriterionResult(criterion_id=check_id, description=f"Check {check_id}", passed=True, method="judgment")
    passed = verdict == "passed"
    check = CheckResult(criterion_id=check_id, passed=passed, blocked=verdict == "blocked")
    return CriterionResult(criterion_id=check_id, description=f"Check {check_id}", passed=passed, method="assertion", check_result=check)


def _held(contract: Contract, verdicts: list[str]) -> ContractOutcome:
    rows = [_row(c.id, verdict) for c, verdict in zip(contract.criteria, verdicts, strict=False)]
    return ContractOutcome(contract=contract, verification=VerificationResult(passed=all(r.passed for r in rows), criteria_results=rows))


def _outcome(contract: Contract, verdicts: list[str], *, earlier: ContractOutcome | None = None, **more: object) -> RunOutcome:
    """A run that changed ``app.js`` and ended with these verdicts for the first checks of ``contract``."""
    held = [_held(contract, verdicts)] + ([earlier] if earlier is not None else [])
    final = RunResult(run_id="r1", project_dir=".", started_at="2026-12-20T00:00:00Z", contracts=held, decision=decide(held))
    done = all(v == "passed" for v in verdicts)
    fields: dict[str, object] = {
        "run_id": "r1", "contract_id": contract.id, "agent": "scripted", "changed_files": ["app.js"], "final": final,
        "terminal": "succeeded" if done else "failed_checks", "reason": "" if done else LONG_REASON,
    }  # fmt: skip
    return RunOutcome.model_validate({**fields, **more})


def _three(root: Path) -> Contract:
    """The project's approved contract, cut to three checks."""
    contract = ContractStore(root).load("todo-basics")
    return contract.model_copy(update={"criteria": contract.criteria[:3]})


def _change(root: Path) -> None:
    (root / "app.js").write_text("// what the agent left\n", encoding="utf-8")


def _remote_heads(root: Path) -> list[str]:
    return [line.split("refs/heads/")[1] for line in git(root, "ls-remote", "--heads", "origin").splitlines()]


# -- the count ------------------------------------------------------------------------------------


def test_only_the_goals_own_checks_that_ran_and_passed_count(repo: Path) -> None:  # noqa: F811
    contract = _three(repo)
    other = Contract(id="earlier", goal="An earlier goal", criteria=[AcceptanceCriterion(id="old", description="Old")]).approved_by("t")
    earlier = _held(other, ["passed"])  # another contract's check that passes is not this goal's

    assert own_checks(_outcome(contract, ["failed", "failed", "failed"], earlier=earlier), contract) == (0, 3)
    assert nothing_passed(_outcome(contract, ["failed", "failed", "failed"], earlier=earlier), contract)
    # "Could not be checked" is not a pass, and neither is a model's opinion.
    assert own_checks(_outcome(contract, ["blocked", "judged", "failed"]), contract) == (0, 3)
    assert own_checks(_outcome(contract, ["passed", "failed", "blocked"]), contract) == (1, 3)
    assert not nothing_passed(_outcome(contract, ["passed", "failed", "blocked"]), contract)
    assert not nothing_passed(_outcome(contract, ["passed", "passed", "passed"]), contract)


def test_a_run_with_no_result_has_passed_none_of_the_contracts_checks(repo: Path) -> None:  # noqa: F811
    contract = _three(repo)
    outcome = RunOutcome(run_id="r1", contract_id=contract.id, agent="scripted", terminal="agent_error", reason="it stopped")
    assert own_checks(outcome, contract) == (0, 3) and nothing_passed(outcome, contract)


# -- nothing passed: nothing is published unless a person says so ---------------------------------


def test_nothing_is_pushed_when_none_of_the_goals_checks_passed(repo: Path) -> None:  # noqa: F811
    plan = plan_handoff(repo)
    contract = _three(repo)
    _change(repo)
    github = FakeGitHub()  # noqa: F811

    handoff = hand_off(plan, _outcome(contract, ["failed", "failed", "blocked"]), contract, client_factory=github.factory)

    assert handoff is not None and not handoff.pushed and not handoff.is_pull_request and handoff.url is None and handoff.draft
    assert github.pulls == [] and _remote_heads(repo) == ["main"]
    assert "Not pushed: none of this goal's 3 checks passed." in handoff.note
    assert "`git push -u origin contexer/todo-basics` and open the pull request yourself, or run again." in handoff.note
    # The work is kept: one commit on the local branch.
    assert git(repo, "branch", "--show-current") == handoff.branch == "contexer/todo-basics"
    assert git(repo, "rev-list", "--count", "main..contexer/todo-basics") == "1"


def test_with_yes_the_command_does_not_ask_and_does_not_push(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:  # noqa: F811
    from contexer.cli import run_cli

    plan = plan_handoff(repo)
    contract = _three(repo)
    _change(repo)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)  # even at a terminal, --yes answers nothing for the person
    monkeypatch.setattr(typer, "confirm", lambda *_a, **_k: pytest.fail("asked with --yes"))

    with pytest.raises(typer.Exit):
        run_cli._finish(Console(width=200, force_terminal=False), _outcome(contract, ["failed"] * 3), contract, plan, True, None, False, yes=True)

    assert _remote_heads(repo) == ["main"]
    assert "contexer/todo-basics" in git(repo, "branch", "--list", "contexer/*")
    shown = " ".join(capsys.readouterr().out.split())
    assert "Not pushed: none of this goal's 3 checks passed." in shown


@pytest.mark.parametrize("json_output", [False, True])
def test_with_nobody_there_the_command_does_not_ask_and_does_not_push(repo: Path, monkeypatch: pytest.MonkeyPatch, json_output: bool) -> None:  # noqa: F811
    from contexer.cli import run_cli

    plan = plan_handoff(repo)
    contract = _three(repo)
    _change(repo)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: json_output)  # --json answers nothing either
    monkeypatch.setattr(typer, "confirm", lambda *_a, **_k: pytest.fail("asked with nobody there"))

    with pytest.raises(typer.Exit):
        run_cli._finish(Console(quiet=True), _outcome(contract, ["failed"] * 3), contract, plan, True, None, False, json_output)

    assert _remote_heads(repo) == ["main"]


@pytest.mark.parametrize("answer", [True, False])
def test_at_a_terminal_the_person_is_asked_once(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys, answer: bool) -> None:  # noqa: F811
    from contexer.cli import run_cli

    plan = plan_handoff(repo)
    contract = _three(repo)
    _change(repo)
    asked: list[str] = []

    def confirm(text: str, default: bool = True, **_k: object) -> bool:
        asked.append(text)
        assert default is False  # Enter alone publishes nothing
        return answer

    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    monkeypatch.setattr(typer, "confirm", confirm)
    monkeypatch.setattr("contexer.github.handoff.github_token", lambda: None)  # a link, no API call

    with pytest.raises(typer.Exit):
        run_cli._finish(Console(width=200, force_terminal=False), _outcome(contract, ["failed"] * 3), contract, plan, True, None, False)

    assert len(asked) == 1 and "draft" in asked[0]
    assert "None of this goal's 3 checks passed" in " ".join(capsys.readouterr().out.split())  # said before the question
    assert ("contexer/todo-basics" in _remote_heads(repo)) is answer


def test_a_run_with_a_passing_check_is_not_asked_about(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from contexer.cli import run_cli

    plan = plan_handoff(repo)
    contract = _three(repo)
    _change(repo)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    monkeypatch.setattr(typer, "confirm", lambda *_a, **_k: pytest.fail("asked although a check passed"))
    monkeypatch.setattr("contexer.github.handoff.github_token", lambda: None)

    with pytest.raises(typer.Exit):
        run_cli._finish(Console(quiet=True), _outcome(contract, ["passed", "failed", "failed"]), contract, plan, True, None, False)

    assert "contexer/todo-basics" in _remote_heads(repo)


def test_the_flag_opens_the_draft_with_nobody_there(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from contexer.cli import run_cli

    plan = plan_handoff(repo)
    contract = _three(repo)
    _change(repo)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: False)
    monkeypatch.setattr(typer, "confirm", lambda *_a, **_k: pytest.fail("asked although the flag answers"))
    monkeypatch.setattr("contexer.github.handoff.github_token", lambda: None)

    with pytest.raises(typer.Exit):
        run_cli._finish(
            Console(quiet=True), _outcome(contract, ["failed"] * 3), contract, plan, True, None, False, yes=True, draft_anyway=True
        )

    assert "contexer/todo-basics" in _remote_heads(repo)


def test_the_flag_goes_with_a_pull_request(tmp_path: Path) -> None:
    shown = CliRunner().invoke(app, ["run", "--help"])
    assert "--draft-anyway" in " ".join(shown.output.split())
    refused = CliRunner().invoke(app, ["run", "Users can add a task", "--dir", str(tmp_path), "--draft-anyway"])
    assert refused.exit_code == 2 and "--draft-anyway goes with --pr or --issue N" in " ".join(refused.output.split())


def test_a_secret_is_still_not_pushed_when_the_person_said_yes(repo: Path) -> None:  # noqa: F811
    plan = plan_handoff(repo)
    contract = _three(repo)
    key = "sk-ant-" + "api03-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0"
    (repo / "app.js").write_text(f'const KEY = "{key}";\n', encoding="utf-8")

    handoff = hand_off(plan, _outcome(contract, ["failed"] * 3), contract, client_factory=FakeGitHub().factory, unproven_allowed=True)

    assert handoff is not None and not handoff.pushed and "looks like a secret" in handoff.note
    assert _remote_heads(repo) == ["main"]


# -- the title and the top of the text ------------------------------------------------------------


def test_a_draft_for_a_run_with_one_check_failing_says_so_in_its_title(repo: Path) -> None:  # noqa: F811
    plan = plan_handoff(repo)
    contract = ContractStore(repo).load("todo-basics")
    contract = contract.model_copy(update={"criteria": contract.criteria[:2]})
    _change(repo)
    github = FakeGitHub()  # noqa: F811

    handoff = hand_off(plan, _outcome(contract, ["passed", "failed"]), contract, client_factory=github.factory)

    assert handoff is not None and handoff.is_pull_request and handoff.draft and handoff.pushed
    pull = github.pulls[0]
    assert pull["draft"] is True
    assert pull["title"].startswith("[1 of 2 checks failing] " + contract.goal.strip()[:20])
    assert len(pull["title"]) <= 100
    # The commit's subject is the goal, as it was: the count is the pull request's.
    assert git(repo, "log", "-1", "--format=%s").startswith(contract.goal.strip()[:20])


def test_a_long_goal_is_cut_so_the_title_with_its_count_keeps_the_limit(repo: Path) -> None:  # noqa: F811
    contract = _three(repo).model_copy(update={"goal": "Users can add a task and see it in the list " * 6})
    github = FakeGitHub()  # noqa: F811
    plan = plan_handoff(repo)
    _change(repo)

    hand_off(plan, _outcome(contract, ["failed", "failed", "blocked"]), contract, client_factory=github.factory, unproven_allowed=True)

    title = github.pulls[0]["title"]
    assert title.startswith("[3 of 3 checks failing] Users can add a task") and title.endswith("…") and len(title) <= 100


def test_a_run_that_succeeded_keeps_its_title(repo: Path) -> None:  # noqa: F811
    plan = plan_handoff(repo)
    contract = _three(repo)
    _change(repo)
    github = FakeGitHub()  # noqa: F811

    handoff = hand_off(plan, _outcome(contract, ["passed"] * 3), contract, client_factory=github.factory)

    assert handoff is not None and handoff.is_pull_request and not handoff.draft
    title = github.pulls[0]["title"]
    assert title == contract.goal.strip().splitlines()[0][:100] and "[" not in title


def test_a_run_that_failed_on_an_earlier_check_alone_does_not_say_zero_failing(repo: Path) -> None:  # noqa: F811
    contract = _three(repo)
    outcome = _outcome(contract, ["passed"] * 3, terminal="failed_checks", reason="an earlier check broke")
    plan = plan_handoff(repo)
    _change(repo)
    github = FakeGitHub()  # noqa: F811

    hand_off(plan, outcome, contract, client_factory=github.factory)

    assert github.pulls[0]["title"].startswith("[not done] ") and "0 of 3" not in github.pulls[0]["title"]


def test_the_text_opens_with_one_sentence_and_folds_what_failed(repo: Path) -> None:  # noqa: F811
    contract = _three(repo)
    body = pull_request_body(_outcome(contract, ["passed", "failed", "blocked"]), contract)

    top, rest = body.split("\n", 1)
    assert top == "⚠️ **Not done yet:** 2 of this goal's 3 checks did not pass."
    assert len(top) < 200  # the raw failure text is not the first thing read
    folded = rest.split("<details>", 1)[1].split("</details>", 1)[0]
    assert "<summary>What the run said</summary>" in folded and LONG_REASON.strip()[:80] in folded
    assert rest.index("<details>") < rest.index("### Goal")
    assert "| ❌ |" in body and "| ❔ |" in body  # the table of checks is as it was


def test_the_text_says_which_attempt_was_kept_when_the_run_says(repo: Path) -> None:  # noqa: F811
    contract = _three(repo)
    turn = {"status": "completed"}
    attempts = [
        {"n": n, "kind": "implement" if n == 1 else "repair", "fresh_session": n == 1, "agent": turn, "snapshot": f"s{n}",
         "outcome": "failed_checks", "score": 0}
        for n in (1, 2, 3)
    ]  # fmt: skip
    outcome = _outcome(contract, ["failed", "failed", "failed"], attempts=attempts, best_attempt=2)

    top = pull_request_body(outcome, contract).split("\n", 1)[0]

    assert top == "⚠️ **Not done yet:** none of this goal's 3 checks passed (attempt 2 of 3 kept)."


def test_the_warnings_stay_above_the_goal(repo: Path) -> None:  # noqa: F811
    from contexer.contract.store import AUTOMATIC_APPROVAL

    contract = _three(repo)
    assert contract.approval is not None
    automatic = contract.model_copy(update={"approval": contract.approval.model_copy(update={"by": AUTOMATIC_APPROVAL})})

    body = pull_request_body(_outcome(automatic, ["passed", "failed", "failed"]), automatic)

    assert "**The checks were approved automatically (`--yes`).**" in body
    assert body.index("approved automatically") < body.index("### Goal")


# -- the issue flow reports a failed run, as before -----------------------------------------------


def test_an_issue_build_where_no_check_passed_still_opens_its_draft_and_says_so_on_the_issue(github, tmp_path: Path) -> None:  # noqa: F811
    fake, root = github
    two = _contract().model_copy(update={"criteria": _contract().criteria[:2]})  # both need the app's script
    fake.comments.append({"id": 50, "body": draft_comment(two, None), "user": BOT})
    fake.comments.append({"id": 51, "body": "/contexer approve", "user": {"login": "alice", "type": "User"}})
    turns = tmp_path / "turns.json"
    broken = {"app.js": "throw new Error('broken');\n", "index.html": "<!doctype html><title>Gone</title><p>Nothing here.</p>\n"}
    turns.write_text(json.dumps([broken]), encoding="utf-8")

    result = CliRunner().invoke(
        app, ["issue", "build", "7", "--by", "alice", "--dir", str(root), "--agent", "scripted", "--model", str(turns), "--rounds", "0"]
    )

    assert result.exit_code != 0, result.output
    pull = fake.pulls[0]
    assert pull["draft"] and pull["head"] == "contexer/todo-basics"
    assert pull["title"].startswith("[2 of 2 checks failing] ")
    assert git(root, "ls-remote", "--heads", "origin", "contexer/todo-basics")
    status = fake.comments[-1]["body"]
    assert "⚠️ Not done" in status and "Draft pull request: https://github.com/acme/todo/pull/8" in status
