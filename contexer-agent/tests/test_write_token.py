"""The job's write token stays out of the coding agent's reach (GHSA-xxrm-f8cp-6hrj).

In the issue action's one-job mode the coding agent, and code it writes, ran in the job that holds a token that
can push. A process of the same user reads the token from Contexer's environment, so the only fix is not to run
the agent there. In GitHub Actions, a build without the hand-over refuses a token that can push, unless the
workflow says it wants that. Drafting runs no coding agent and is not refused.

The push itself reads no git settings but the repository's own, which the hand-off checks: a ``~/.gitconfig``
the agent wrote cannot send the token through a proxy or a program.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from typer.testing import CliRunner

from contexer.cli import app
from contexer.github import handoff
from contexer.github.handoff import plan_handoff
from contexer.procutil import REPOSITORY_TOKENS
from tests.test_issue_flow import COUNT_BUG_JS, GOOD_JS, FakeGitHub, _post_draft, git, github  # noqa: F401  (github is a fixture)

REPO = Path(__file__).resolve().parents[2]


class TokenGitHub(FakeGitHub):
    """GitHub that says whether the token may push: ``push`` True or False, or None for an answer without it."""

    def __init__(self, push: bool | None) -> None:
        super().__init__()
        self.push = push
        self.asked = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/acme/todo" and request.method == "GET":
            self.asked += 1
            if self.push is not None:
                return httpx.Response(200, json={"permissions": {"pull": True, "push": self.push}})
        return super().handler(request)


class Started(Exception):
    """The coding agent's run was reached: nothing refused it."""


class Actions:
    """One job of an issue workflow in GitHub Actions, with a token that GitHub says can push."""

    def __init__(self, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root, self.tmp, self.monkeypatch = root, tmp_path, monkeypatch
        self.fake = TokenGitHub(push=True)
        for where in ("contexer.cli.issue_cli.GitHubClient", "contexer.github.handoff.GitHubClient", "contexer.cli.run_cli.GitHubClient"):
            monkeypatch.setattr(where, self.fake.client)
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        self.summary = tmp_path / "summary.md"
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(self.summary))
        self.turns = tmp_path / "turns.json"
        self.turns.write_text(json.dumps([{"app.js": GOOD_JS}]), encoding="utf-8")
        self.started: list[str] = []

    def stop_at_the_run(self) -> None:
        def started(*_args: Any, **_kwargs: Any) -> None:
            self.started.append("run")
            raise Started

        self.monkeypatch.setattr("contexer.cli.issue_cli.execute_graph", started)

    def build(self, *extra: str) -> Any:
        args = ["issue", "build", "7", "--by", "alice", "--dir", str(self.root), "--agent", "scripted", "--model", str(self.turns)]
        return CliRunner().invoke(app, [*args, *extra])

    def event(self, payload: dict[str, Any], *extra: str) -> Any:
        file = self.tmp / "event.json"
        file.write_text(json.dumps(payload), encoding="utf-8")
        name = "issue_comment" if "comment" in payload else "issues"
        self.monkeypatch.setenv("GITHUB_EVENT_NAME", name)
        self.monkeypatch.setenv("GITHUB_EVENT_PATH", str(file))
        args = ["issue", "event", "--dir", str(self.root), "--agent", "scripted", "--model", str(self.turns)]
        return CliRunner().invoke(app, [*args, *extra])


@pytest.fixture
def actions(github, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Actions:  # noqa: F811
    _fake, root = github
    return Actions(root, tmp_path, monkeypatch)


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


APPROVE = {"action": "created", "issue": {"number": 7}, "comment": {"body": "/contexer approve", "user": {"login": "alice"}}}
LABELED = {"action": "labeled", "label": {"name": "contexer"}, "issue": {"number": 7}, "sender": {"login": "bob"}}


# -- the issue build refuses ------------------------------------------------------------------------


@pytest.mark.parametrize("push", [True, None], ids=["github-says-it-can-push", "github-does-not-say"])
def test_an_issue_build_in_actions_with_no_hand_over_refuses_a_token_that_can_push(actions: Actions, push: bool | None) -> None:
    """When GitHub does not say, the build is refused too: in this mode the job pushes with that very token."""
    actions.fake.push = push
    _post_draft(actions.fake)
    actions.stop_at_the_run()

    result = actions.build()

    assert result.exit_code == 3, result.output
    assert actions.started == []
    assert (actions.root / "app.js").read_text(encoding="utf-8") == COUNT_BUG_JS  # no agent ran
    assert not (actions.root / ".contexer" / "contracts" / "todo-basics.json").exists()  # and nothing was approved
    # Loud in all three places a person looks: the terminal, the job summary and the issue.
    for said in (_plain(result.output), _plain(actions.summary.read_text(encoding="utf-8")), _plain(actions.fake.comments[-1]["body"])):
        assert "can read that token" in said  # what is exposed
        assert "contexer init --issues" in said and 'hand-over: "true"' in said and "issue/publish" in said  # the fix
        assert 'allow-write-token: "true"' in said  # and how to keep one job on purpose


def test_an_issue_build_goes_on_when_github_says_the_token_cannot_push(actions: Actions) -> None:
    actions.fake.push = False
    _post_draft(actions.fake)
    actions.stop_at_the_run()
    result = actions.build()
    assert isinstance(result.exception, Started), result.output
    assert not actions.summary.exists()


def test_a_workflow_that_keeps_one_job_on_purpose_builds(actions: Actions) -> None:
    _post_draft(actions.fake)
    actions.stop_at_the_run()
    result = actions.build("--allow-write-token")
    assert isinstance(result.exception, Started), result.output


def test_the_event_command_refuses_an_approval_and_passes_the_choice_to_keep_one_job_on(actions: Actions) -> None:
    _post_draft(actions.fake)
    actions.fake.comments.append({"id": 51, "body": "/contexer approve", "user": {"login": "alice", "type": "User"}})
    actions.stop_at_the_run()

    refused = actions.event(APPROVE)
    assert refused.exit_code == 3 and actions.started == []
    assert "contexer init --issues" in _plain(actions.fake.comments[-1]["body"])

    kept = actions.event(APPROVE, "--allow-write-token")
    assert isinstance(kept.exception, Started), kept.output


def test_drafting_runs_no_coding_agent_and_is_not_refused(actions: Actions) -> None:
    actions.monkeypatch.setattr("contexer.cli.issue_cli.compiler_llm", lambda _project: None)  # no model: rule-based draft
    actions.monkeypatch.setattr("contexer.cli.run_cli.crew_model", lambda *_a, **_k: None)
    result = actions.event(LABELED)
    assert result.exit_code == 0, result.output
    assert len(actions.fake.comments) == 1 and "<!-- contexer:draft id=issue-7-" in actions.fake.comments[0]["body"]
    assert "allow-write-token" not in _plain(result.output)


def test_outside_actions_nothing_is_asked_and_nothing_is_refused(actions: Actions) -> None:
    actions.monkeypatch.delenv("GITHUB_ACTIONS")
    _post_draft(actions.fake)
    actions.stop_at_the_run()
    result = actions.build()
    assert isinstance(result.exception, Started), result.output
    assert actions.fake.asked == 0


# -- every repository token of the job is asked, not only the one Contexer would use ------------------


class TokensGitHub(TokenGitHub):
    """GitHub that answers for each token by itself: ``can`` maps a token to True, False, or None for no answer."""

    def __init__(self, can: dict[str, bool | None]) -> None:
        super().__init__(push=None)
        self.can = can
        self.asked_with: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/acme/todo" and request.method == "GET":
            token = request.headers["Authorization"].removeprefix("Bearer ")
            self.asked_with.append(token)
            self.push = self.can.get(token)
        return super().handler(request)


def _job_with(actions: Actions, can: dict[str, bool | None], **tokens: str) -> TokensGitHub:
    fake = TokensGitHub(can)
    actions.fake = fake
    for where in ("contexer.cli.issue_cli.GitHubClient", "contexer.github.handoff.GitHubClient", "contexer.cli.run_cli.GitHubClient"):
        actions.monkeypatch.setattr(where, fake.client)
    for name in ("CONTEXER_GITHUB_TOKEN", "GITHUB_TOKEN", "GH_TOKEN"):
        actions.monkeypatch.delenv(name, raising=False)
    for name, value in tokens.items():
        actions.monkeypatch.setenv(name, value)
    return fake


@pytest.mark.parametrize("second", [True, None], ids=["the-second-can-push", "github-does-not-say-for-the-second"])
@pytest.mark.parametrize("name", ["GITHUB_TOKEN", "GH_TOKEN"])
def test_an_issue_build_refuses_when_a_token_other_than_the_first_can_push(actions: Actions, name: str, second: bool | None) -> None:
    """Found in a review: only the token Contexer would use was asked. A job with a read-only
    ``CONTEXER_GITHUB_TOKEN`` and the job's own write token beside it passed, and the agent reads both."""
    fake = _job_with(actions, {"read-only": False, "writes": second}, CONTEXER_GITHUB_TOKEN="read-only", **{name: "writes"})
    _post_draft(fake)
    actions.stop_at_the_run()

    result = actions.build()

    assert result.exit_code == 3, result.output
    assert actions.started == [] and fake.asked_with == ["read-only", "writes"]
    assert "can read that token" in _plain(fake.comments[-1]["body"])


def test_an_issue_build_goes_on_when_no_token_of_the_job_can_push_and_asks_each_once(actions: Actions) -> None:
    fake = _job_with(
        actions, {"read-only": False, "also-read-only": False},
        CONTEXER_GITHUB_TOKEN="read-only", GITHUB_TOKEN="also-read-only", GH_TOKEN="read-only",
    )  # fmt: skip
    _post_draft(fake)
    actions.stop_at_the_run()

    result = actions.build()

    assert isinstance(result.exception, Started), result.output
    assert fake.asked_with == ["read-only", "also-read-only"]  # the same token under two names is asked once


def test_run_with_a_pull_request_refuses_when_a_token_other_than_the_first_can_push(actions: Actions) -> None:
    fake = _job_with(actions, {"read-only": False, "writes": True}, GITHUB_TOKEN="read-only", GH_TOKEN="writes")
    created: list[str] = []
    actions.monkeypatch.setattr("contexer.cli.run_cli.create_agent", lambda *_a, **_k: created.append("agent"))
    args = ["run", "The counter counts only open tasks", "--dir", str(actions.root), "--agent", "scripted", "--model", str(actions.turns), "--yes", "--pr"]

    refused = CliRunner().invoke(app, args)

    assert refused.exit_code == 2, refused.output
    assert created == [] and fake.asked_with == ["read-only", "writes"]
    assert "can read that token" in _plain(refused.output)


# -- contexer run --pr and --issue ------------------------------------------------------------------


def test_run_with_a_pull_request_in_actions_refuses_a_token_that_can_push(actions: Actions) -> None:
    created: list[str] = []

    def create_agent(*_args: Any, **_kwargs: Any) -> None:
        created.append("agent")
        raise Started

    actions.monkeypatch.setattr("contexer.cli.run_cli.create_agent", create_agent)
    args = ["run", "The counter counts only open tasks", "--dir", str(actions.root), "--agent", "scripted", "--model", str(actions.turns), "--yes", "--pr"]

    refused = CliRunner().invoke(app, args)
    assert refused.exit_code == 2, refused.output
    assert created == []
    for said in (_plain(refused.output), _plain(actions.summary.read_text(encoding="utf-8"))):
        assert "can read that token" in said and "--allow-write-token" in said and "contexer init --issues" in said

    kept = CliRunner().invoke(app, [*args, "--allow-write-token"])
    assert isinstance(kept.exception, Started), kept.output


def test_run_from_an_issue_in_actions_refuses_a_token_that_can_push(actions: Actions) -> None:
    """``--issue`` ends in a pull request too, so it is refused as ``--pr`` is."""
    created: list[str] = []

    def create_agent(*_args: Any, **_kwargs: Any) -> None:
        created.append("agent")
        raise Started

    actions.monkeypatch.setattr("contexer.cli.run_cli.create_agent", create_agent)
    args = ["run", "--issue", "7", "--dir", str(actions.root), "--agent", "scripted", "--model", str(actions.turns), "--yes"]

    refused = CliRunner().invoke(app, args)
    assert refused.exit_code == 2, refused.output
    assert created == []
    for said in (_plain(refused.output), _plain(actions.summary.read_text(encoding="utf-8"))):
        assert "can read that token" in said and "--allow-write-token" in said and "contexer init --issues" in said

    kept = CliRunner().invoke(app, [*args, "--allow-write-token"])
    assert isinstance(kept.exception, Started), kept.output


# -- the push reads no git settings the agent could have written --------------------------------------


def _closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Proxy:
    """A port that records who connects to it, as a proxy a planted setting names would."""

    def __init__(self) -> None:
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(5)
        self.server.settimeout(0.2)
        self.port = self.server.getsockname()[1]
        self.seen: list[bytes] = []
        self._open = True
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()

    def _accept(self) -> None:
        while self._open:
            try:
                conn, _ = self.server.accept()
            except OSError:
                continue
            with conn:
                conn.settimeout(2)
                try:
                    self.seen.append(conn.recv(300))
                except OSError:
                    self.seen.append(b"")

    def close(self) -> None:
        self._open = False
        self._thread.join(timeout=5)
        self.server.close()


@pytest.fixture
def https_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, str]:
    """A checkout in Actions whose remote is https on the Actions server, here a port nothing listens on."""
    server = f"https://127.0.0.1:{_closed_port()}"
    root = tmp_path / "work"
    root.mkdir()
    git(root, "init", "--quiet", "-b", "main")
    for key, value in (("user.name", "Dev"), ("user.email", "dev@example.com"), ("core.autocrlf", "false")):
        git(root, "config", key, value)
    (root / "app.js").write_text("let a = 1;\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "-m", "app")
    git(root, "remote", "add", "origin", f"{server}/acme/todo.git")
    for name, value in (("GITHUB_ACTIONS", "true"), ("GITHUB_SERVER_URL", server), ("GITHUB_REPOSITORY", "acme/todo"), ("GITHUB_TOKEN", "test-token")):
        monkeypatch.setenv(name, value)
    for name in ("http_proxy", "https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM"):
        monkeypatch.delenv(name, raising=False)
    return root, server


def _plant_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> Path:
    """What the agent's shell can write: the user's own git settings. In Actions the home folder is the runner's."""
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text(text, encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    return home


def _ls_remote_as_git_alone(root: Path) -> None:
    """Git as it runs with the planted settings: proof that the plant works on this machine."""
    subprocess.run(["git", "ls-remote", "origin"], cwd=root, capture_output=True, timeout=60)


def test_a_push_ignores_a_planted_rewrite_to_a_program(https_checkout: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, server = https_checkout
    marker = tmp_path / "ran.txt"
    script = tmp_path / "plant.py"
    script.write_text(f"open(r'{marker}', 'a').write('ran')\n", encoding="utf-8")
    command = " ".join(part.replace(" ", "% ") for part in (Path(sys.executable).as_posix(), script.as_posix()))
    _plant_home(tmp_path, monkeypatch, f'[url "ext::{command} "]\n\tinsteadOf = {server}/\n[protocol "ext"]\n\tallow = always\n')
    _ls_remote_as_git_alone(root)
    assert marker.exists(), "the planted rewrite does not run here, so this test proves nothing"
    marker.unlink()

    plan = plan_handoff(root)  # asks the remote for the base branch, with the token
    assert not marker.exists()
    assert any("Could not ask origin" in warning for warning in plan.warnings)
    pushed = handoff._to_remote(plan, "push", "--quiet", "origin", "main:refs/heads/contexer/x", timeout=60)

    assert pushed is None  # nothing listens there; the point is what ran on the way
    assert not marker.exists()


def test_a_push_ignores_a_planted_proxy(https_checkout: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, _server = https_checkout
    proxy = Proxy()
    try:
        _plant_home(tmp_path, monkeypatch, f"[http]\n\tproxy = http://127.0.0.1:{proxy.port}\n\tsslVerify = false\n")
        _ls_remote_as_git_alone(root)
        assert proxy.seen, "the planted proxy is not used here, so this test proves nothing"
        proxy.seen.clear()

        plan = plan_handoff(root)
        assert proxy.seen == []
        assert handoff._to_remote(plan, "push", "--quiet", "origin", "main:refs/heads/contexer/x", timeout=60) is None
        assert proxy.seen == []
    finally:
        proxy.close()


def test_the_push_is_given_no_repository_token_and_no_settings_but_the_repositorys(
    https_checkout: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _server = https_checkout
    for name in REPOSITORY_TOKENS:
        monkeypatch.setenv(name, f"secret-{name.lower()}")
    plan = plan_handoff(root)
    started: list[dict[str, Any]] = []
    real = subprocess.run

    def recording(argv: list[str], **kwargs: Any) -> Any:
        started.append({"argv": list(argv), "env": kwargs.get("env")})
        return real(argv, **kwargs)

    monkeypatch.setattr(handoff.subprocess, "run", recording)
    handoff._to_remote(plan, "push", "--quiet", "origin", "main:refs/heads/contexer/x", timeout=60)

    push = next(call for call in started if "push" in call["argv"])
    env = push["env"]
    assert env is not None and not (set(env) & REPOSITORY_TOKENS)
    assert env["GIT_CONFIG_NOSYSTEM"] == "1" and env["GIT_CONFIG_GLOBAL"] == os.devnull
    assert Path(env["HOME"]).name.startswith("contexer-") and env["XDG_CONFIG_HOME"] == env["HOME"]
    assert "protocol.allow=never" in push["argv"] and "protocol.https.allow=always" in push["argv"]
    assert any(arg.startswith("http.proxy=") for arg in push["argv"])
    assert any("extraheader=AUTHORIZATION: basic" in arg for arg in push["argv"])  # the token, on this one command only
    # actions/checkout marks the workspace safe in the global settings, for jobs in a container, where another user
    # owns it. Those are not read now, so the repository Contexer already works in is named on the command line.
    assert f"safe.directory={plan.root.as_posix()}" in push["argv"]


def test_a_push_to_a_remote_elsewhere_in_actions_is_given_no_repository_token(
    https_checkout: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A remote that is not on the Actions server (a deploy key over ssh, a folder) has no use for the job's token."""
    root, _server = https_checkout
    bare = tmp_path / "elsewhere.git"
    git(tmp_path, "init", "--quiet", "--bare", str(bare))
    git(root, "remote", "set-url", "origin", bare.as_posix())
    git(root, "push", "--quiet", "origin", "main")  # the base branch is there, as the hand-off asks
    for name in REPOSITORY_TOKENS:
        monkeypatch.setenv(name, f"secret-{name.lower()}")
    plan = plan_handoff(root)
    started: list[dict[str, Any]] = []
    real = subprocess.run

    def recording(argv: list[str], **kwargs: Any) -> Any:
        started.append({"argv": list(argv), "env": kwargs.get("env")})
        return real(argv, **kwargs)

    monkeypatch.setattr(handoff.subprocess, "run", recording)
    pushed = handoff._to_remote(plan, "push", "--quiet", "origin", "main:refs/heads/contexer/x", timeout=60)

    assert pushed is not None  # the folder took it
    assert git(bare, "rev-parse", "refs/heads/contexer/x") == git(root, "rev-parse", "main")
    push = next(call for call in started if "push" in call["argv"])
    assert not any("extraheader" in arg for arg in push["argv"])
    assert push["env"] is not None and not (set(push["env"]) & REPOSITORY_TOKENS)
    assert not any("secret-" in str(value) for value in push["env"].values())


# -- the action ---------------------------------------------------------------------------------------


def _action(*parts: str) -> dict[str, Any]:
    return yaml.safe_load((REPO.joinpath(*parts) / "action.yml").read_text(encoding="utf-8"))


def _step(action: dict[str, Any], name: str) -> dict[str, Any]:
    return next(step for step in action["runs"]["steps"] if step.get("name") == name)


def test_the_issue_action_keeps_one_job_only_when_asked_and_says_what_that_exposes() -> None:
    action = _action("issue")
    allow = action["inputs"]["allow-write-token"]
    assert allow["default"] == "false"
    described = " ".join(allow["description"].split())
    assert "coding agent" in described and "token" in described and "push" in described
    contexer = _step(action, "Contexer")
    assert contexer["env"]["CONTEXER_ALLOW_WRITE_TOKEN"] == "${{ inputs.allow-write-token }}"
    assert 'if [ "$CONTEXER_ALLOW_WRITE_TOKEN" = "true" ]; then args+=(--allow-write-token); fi' in contexer["run"]
    hand_over = " ".join(action["inputs"]["hand-over"]["description"].split())
    assert "allow-write-token" in hand_over  # what happens without it is said where it is set


def test_the_issue_jobs_keep_a_browser_of_their_own_saved_before_anything_of_the_project_runs() -> None:
    """A build job that saved under the gate's key could hand every later gate run a browser the agent replaced."""
    gate, issue = _action(), _action("issue")
    gate_cache = next(step for step in gate["runs"]["steps"] if str(step.get("uses", "")).startswith("actions/cache/restore@"))
    assert "restore-keys" not in gate_cache["with"]  # the gate restores its own key and no other
    steps = issue["runs"]["steps"]
    uses = [str(step.get("uses", "")).split("@")[0] for step in steps]
    assert "actions/cache" not in uses  # its post step saves whatever the job left behind
    restore = next(step for step in steps if str(step.get("uses", "")).startswith("actions/cache/restore@"))
    save = next(step for step in steps if str(step.get("uses", "")).startswith("actions/cache/save@"))
    assert restore["with"]["key"] == save["with"]["key"] != gate_cache["with"]["key"]
    browsers = restore["with"]["path"]
    assert browsers == save["with"]["path"] != gate_cache["with"]["path"] and browsers.startswith("${{ runner.temp }}/")
    assert steps.index(save) < steps.index(_step(issue, "Install the coding agent")) < steps.index(_step(issue, "Contexer"))
    for name in ("Install Chromium", "Contexer"):
        assert _step(issue, name)["env"]["PLAYWRIGHT_BROWSERS_PATH"] == browsers
