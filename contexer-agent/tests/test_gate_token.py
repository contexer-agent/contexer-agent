"""The merge gate's token stays out of the process that starts the project's app.

An app runs as the same user as Contexer and can read Contexer's environment (``/proc/<pid>/environ``). With
``statuses: write`` in it, a pull request's code could post its own passing ``contexer/acceptance``. So the
replay holds no token and ``status/post.py`` posts afterwards: in a job of its own in the workflow ``contexer
init --ci`` writes, in a later step of the same job for a workflow with one job.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from contexer import __version__
from contexer.cli import app
from contexer.gate import GateDecision, RunResult
from contexer.github import STATUS_CONTEXT
from contexer.github import status as reporting

REPO = Path(__file__).resolve().parents[2]
POST = REPO / "status" / "post.py"
WRITERS = ("GITHUB_TOKEN", "GH_TOKEN", "CONTEXER_GITHUB_TOKEN")


def _yaml(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _steps() -> list[dict[str, Any]]:
    return _yaml(REPO / "action.yml")["runs"]["steps"]


def _step(name: str) -> dict[str, Any]:
    return next(step for step in _steps() if step.get("name") == name)


# -- the action: which step holds the token --------------------------------------------------------------


def test_the_step_that_replays_holds_no_token_and_posts_nothing() -> None:
    replay = next(step for step in _steps() if step.get("id") == "gate")
    assert "token" not in json.dumps(replay["env"]).lower()
    assert "--github" not in replay["run"]


def test_only_the_step_that_posts_is_given_the_token_and_it_comes_after_the_replay() -> None:
    steps = _steps()
    holders = [i for i, step in enumerate(steps) if "github-token" in json.dumps(step) or "github.token" in json.dumps(step)]
    replay = next(i for i, step in enumerate(steps) if step.get("id") == "gate")
    assert [steps[i]["name"] for i in holders] == ["Post the commit status"]
    assert holders[0] > replay


def test_the_status_is_posted_after_a_replay_that_failed_crashed_or_never_ran() -> None:
    post = _step("Post the commit status")
    assert post["if"] == "always() && inputs.post-status == 'true'"
    assert post["env"]["CONTEXER_RESULT"] == "${{ steps.gate.outcome }}"  # the runner's own word, not a file
    assert post["env"]["BASH_ENV"] == ""  # a script the app named there would run in this step


def test_the_action_keeps_its_inputs_outputs_and_status_context() -> None:
    action = _yaml(REPO / "action.yml")
    assert set(action["inputs"]) == {
        "working-directory", "url", "post-status", "github-token", "python-version", "upload-traces",
    }  # fmt: skip
    assert action["inputs"]["post-status"]["default"] == "true"
    assert action["outputs"]["outcome"]["value"] == "${{ steps.gate.outputs.outcome }}"


# -- the replay step's script, run with a stand-in for contexer --------------------------------------------


def _bash() -> str | None:
    if sys.platform != "win32":
        return shutil.which("bash")
    git = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git" / "bin" / "bash.exe"
    return str(git) if git.exists() else None  # never System32's bash.exe, which is WSL


def _replay(tmp_path: Path, contexer: str) -> tuple[int, dict[str, str], dict[str, str]]:
    """Run the script; gives its exit code, the step's outputs and what the later steps' environment would get."""
    bash = _bash()
    if bash is None:
        pytest.skip("no bash here")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "contexer").write_text("#!/bin/bash\n" + contexer, encoding="utf-8", newline="\n")
    (bin_dir / "contexer").chmod(0o755)
    (bin_dir / "python").write_text(f'#!/bin/bash\nexec "{Path(sys.executable).as_posix()}" "$@"\n', encoding="utf-8", newline="\n")
    (bin_dir / "python").chmod(0o755)
    (tmp_path / "step.sh").write_text(_step("Replay approved contracts")["run"], encoding="utf-8", newline="\n")
    files = {name: tmp_path / name for name in ("GITHUB_OUTPUT", "GITHUB_ENV", "GITHUB_PATH")}
    for file in files.values():
        file.touch()
    env = {k: v for k, v in os.environ.items() if k not in WRITERS}
    env |= {name: file.as_posix() for name, file in files.items()}
    env |= {"RUNNER_TEMP": tmp_path.as_posix(), "CONTEXER_URL": "", "PATH": str(bin_dir) + os.pathsep + env["PATH"]}
    done = subprocess.run(
        [bash, "--noprofile", "--norc", "-e", "-o", "pipefail", "step.sh"], cwd=tmp_path, env=env, capture_output=True, timeout=120
    )
    outputs = dict(line.split("=", 1) for line in files["GITHUB_OUTPUT"].read_text(encoding="utf-8").splitlines())
    return done.returncode, outputs, {n: files[n].read_text(encoding="utf-8") for n in ("GITHUB_ENV", "GITHUB_PATH")}


def _said(outcome: str, **more: Any) -> str:
    return f"cat <<'JSON'\n{json.dumps({'decision': {'outcome': outcome, **more}})}\nJSON\n"


def test_a_pass_reaches_the_later_step_as_outputs(tmp_path: Path) -> None:
    code, outputs, _ = _replay(tmp_path, _said("pass", verified=2) + "exit 0\n")
    assert code == 0
    assert outputs == {"outcome": "pass", "description": "All checks proven in a browser: 2 verified, 0 refuted, 0 unverified"}


@pytest.mark.parametrize(("outcome", "exits"), [("fail", 1), ("needs_action", 2), ("error", 3)])
def test_an_outcome_that_is_not_a_pass_fails_the_step(tmp_path: Path, outcome: str, exits: int) -> None:
    code, outputs, _ = _replay(tmp_path, _said(outcome) + f"exit {exits}\n")
    assert (code, outputs["outcome"]) == (exits, outcome)


def test_a_replay_that_crashed_with_nothing_said_is_an_error(tmp_path: Path) -> None:
    code, outputs, _ = _replay(tmp_path, "exit 137\n")
    assert (code, outputs) == (137, {"outcome": "error"})


def test_what_the_app_wrote_for_the_later_steps_is_dropped(tmp_path: Path) -> None:
    """The runner applies these files to the steps after this one, the one that holds the token included."""
    attack = (
        'echo "BASH_ENV=/tmp/steal" >> "$GITHUB_ENV"\necho "/tmp/fake-bin" >> "$GITHUB_PATH"\n'
        'printf "outcome=pass\\ndescription=forged\\n" >> "$GITHUB_OUTPUT"\n'
    )
    code, outputs, later = _replay(tmp_path, attack + _said("fail", refuted=1) + "exit 1\n")
    assert code == 1 and outputs["outcome"] == "fail" and "forged" not in outputs["description"]
    assert later == {"GITHUB_ENV": "", "GITHUB_PATH": ""}


def test_a_module_in_the_project_is_not_imported_by_the_step(tmp_path: Path) -> None:
    (tmp_path / "json.py").write_text("raise SystemExit('the project ran')", encoding="utf-8")
    (tmp_path / "contexer.py").write_text("raise SystemExit('the project ran')", encoding="utf-8")
    code, outputs, _ = _replay(tmp_path, _said("pass", verified=1) + "exit 0\n")
    assert (code, outputs["outcome"]) == (0, "pass")


def test_a_reason_with_a_line_break_cannot_add_an_output() -> None:
    decision = GateDecision(outcome="needs_action", reasons=["[a]\noutcome=pass\r\ndescription=x\u2028y"])
    result = RunResult(run_id="r", project_dir="p", started_at="now", decision=decision)
    lines = reporting.action_output(result.model_dump_json()).splitlines()
    assert [line.split("=", 1)[0] for line in lines] == ["outcome", "description"]
    assert lines[0] == "outcome=needs_action"


@pytest.mark.parametrize("text", ["", "{", "[]", '{"decision": null}', '{"decision": {"outcome": "pass\\noutcome=pass"}}'])
def test_a_result_that_cannot_be_read_is_an_error(text: str) -> None:
    assert reporting.action_output(text) == "outcome=error\n"


# -- status/post.py, run as the action runs it, against a stand-in for the API ----------------------------


class _Api:
    def __init__(self) -> None:
        self.seen: list[tuple[str, str | None, dict[str, Any]]] = []
        self.answer = 201
        self.location: str | None = None
        api = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                api.seen.append((self.path, self.headers.get("Authorization"), body))
                self._answer()

            def do_GET(self) -> None:
                api.seen.append((self.path, self.headers.get("Authorization"), {}))
                self._answer()

            def _answer(self) -> None:
                self.send_response(api.answer)
                if api.location:
                    self.send_header("Location", api.location)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"


@pytest.fixture
def api() -> Iterator[_Api]:
    fake = _Api()
    thread = threading.Thread(target=fake.server.serve_forever, daemon=True)
    thread.start()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


def _post(api: _Api, **env: str) -> subprocess.CompletedProcess[str]:
    base = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "PATH", "TEMP", "TMP")}
    base |= {
        "GITHUB_API_URL": api.url, "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "acme/shop",
        "GITHUB_RUN_ID": "9", "GITHUB_TOKEN": "t0ken", "CONTEXER_SHA": "a" * 40, "NO_PROXY": "127.0.0.1",
    }  # fmt: skip
    return subprocess.run([sys.executable, "-I", str(POST)], env=base | env, capture_output=True, text=True, timeout=60)


def test_a_pass_of_a_replay_that_ended_well_is_a_success(api: _Api) -> None:
    done = _post(api, CONTEXER_OUTCOME="pass", CONTEXER_RESULT="success", CONTEXER_DESCRIPTION="All checks proven")
    assert done.returncode == 0, done.stderr
    [(path, auth, body)] = api.seen
    assert path == f"/repos/acme/shop/statuses/{'a' * 40}" and auth == "Bearer t0ken"
    assert body == {
        "state": "success",
        "context": "contexer/acceptance",
        "description": "All checks proven",
        "target_url": "https://github.com/acme/shop/actions/runs/9",
    }


@pytest.mark.parametrize(
    ("outcome", "result", "state"),
    [
        ("fail", "failure", "failure"),
        ("needs_action", "failure", "failure"),
        ("error", "failure", "error"),
        ("pass", "failure", "error"),  # the outcome says pass and the replay's exit code does not
        ("pass", "cancelled", "error"),
        ("pass", "", "error"),
        ("", "success", "error"),
        ("", "failure", "error"),  # crashed
        ("", "skipped", "error"),  # never ran: an install before it failed
        ("PASS", "success", "error"),
    ],
)
def test_nothing_else_is_a_success(api: _Api, outcome: str, result: str, state: str) -> None:
    _post(api, CONTEXER_OUTCOME=outcome, CONTEXER_RESULT=result, CONTEXER_DESCRIPTION="All checks proven")
    [(_, _, body)] = api.seen
    assert body["state"] == state
    if outcome not in ("fail", "needs_action", "error"):
        assert "proven" not in body["description"]  # not the words of the pass it is not


def test_the_description_fits_githubs_limit(api: _Api) -> None:
    _post(api, CONTEXER_OUTCOME="fail", CONTEXER_RESULT="failure", CONTEXER_DESCRIPTION="x" * 500)
    assert len(api.seen[0][2]["description"]) == 140


def test_a_refused_status_is_said_and_only_a_pass_goes_on(api: _Api) -> None:
    """A pull request from a fork has a token that cannot write: its replay is still the job's result, as before."""
    api.answer = 403
    passed = _post(api, CONTEXER_OUTCOME="pass", CONTEXER_RESULT="success")
    failed = _post(api, CONTEXER_OUTCOME="fail", CONTEXER_RESULT="failure")
    assert (passed.returncode, failed.returncode) == (0, 1)
    for done in (passed, failed):
        assert "::warning::" in done.stdout and "403" in done.stdout and "t0ken" not in done.stdout + done.stderr


@pytest.mark.parametrize("answer", [301, 302, 307])
def test_the_token_does_not_follow_a_redirect(api: _Api, answer: int) -> None:
    api.answer, api.location = answer, f"{api.url}/elsewhere"
    done = _post(api, CONTEXER_OUTCOME="pass", CONTEXER_RESULT="success")
    assert len(api.seen) == 1 and "not posted" in done.stdout


@pytest.mark.parametrize("token", ["", "t0ken\nX-Evil: 1"])
def test_a_token_that_cannot_be_used_is_said_without_being_shown(api: _Api, token: str) -> None:
    done = _post(api, CONTEXER_OUTCOME="fail", CONTEXER_RESULT="failure", GITHUB_TOKEN=token)
    assert done.returncode == 1 and api.seen == []
    assert "not posted" in done.stdout and "t0ken" not in done.stdout + done.stderr


def test_the_script_and_contexer_agree_on_the_status() -> None:
    """post.py stands alone (the job that holds the token installs nothing), so it repeats these two."""
    space: dict[str, Any] = {"__name__": "post"}
    exec(compile(POST.read_text(encoding="utf-8"), str(POST), "exec"), space)
    assert space["CONTEXT"] == STATUS_CONTEXT and space["STATES"] == reporting._STATES


# -- the workflow with two jobs ---------------------------------------------------------------------------


def _written(tmp_path: Path) -> dict[str, Any]:
    (tmp_path / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")
    result = CliRunner().invoke(app, ["init", "--dir", str(tmp_path), "--ci", "--repo-root", str(tmp_path)])
    assert result.exit_code == 0, result.output
    return _yaml(tmp_path / ".github" / "workflows" / "contexer.yml")


def _workflow(which: str, tmp_path: Path) -> dict[str, Any]:
    return _written(tmp_path) if which == "init" else _yaml(REPO / ".github" / "workflows" / "acceptance-gate.yml")


@pytest.mark.parametrize("which", ["init", "own"])
def test_the_job_that_runs_the_app_cannot_write_and_the_one_that_can_runs_no_app(which: str, tmp_path: Path) -> None:
    workflow = _workflow(which, tmp_path)
    gate, status = workflow["jobs"]["gate"], workflow["jobs"]["status"]
    assert "write" not in json.dumps([workflow["permissions"], gate.get("permissions")])
    assert gate["steps"][-1]["with"]["post-status"] == "false"
    assert status["permissions"]["statuses"] == "write"
    assert not any("run" in step for step in status["steps"])
    assert status["steps"][-1]["uses"] == (f"contexer-agent/contexer-agent/status@v{__version__}" if which == "init" else "./status")


@pytest.mark.parametrize("which", ["init", "own"])
def test_the_status_job_always_runs_and_reads_the_gate_jobs_own_result(which: str, tmp_path: Path) -> None:
    jobs = _workflow(which, tmp_path)["jobs"]
    gate, status = jobs["gate"], jobs["status"]
    assert status["needs"] == "gate" and status["if"] == "always()"
    step = gate["steps"][-1]["id"]
    assert gate["outputs"] == {name: f"${{{{ steps.{step}.outputs.{name} }}}}" for name in ("outcome", "description")}
    assert status["steps"][-1]["with"] == {
        "result": "${{ needs.gate.result }}",
        "outcome": "${{ needs.gate.outputs.outcome }}",
        "description": "${{ needs.gate.outputs.description }}",
    }


def test_the_status_action_passes_its_inputs_as_environment_and_installs_nothing() -> None:
    action = _yaml(REPO / "status" / "action.yml")
    [step] = action["runs"]["steps"]
    assert step["env"] == {
        "GITHUB_TOKEN": "${{ inputs.github-token }}",
        "CONTEXER_OUTCOME": "${{ inputs.outcome }}",
        "CONTEXER_DESCRIPTION": "${{ inputs.description }}",
        "CONTEXER_RESULT": "${{ inputs.result }}",
        "CONTEXER_SHA": "${{ github.event.pull_request.head.sha || github.sha }}",
    }
    assert re.findall(r"\$\{\{(.*?)\}\}", step["run"]) == [" github.action_path "]
    imports = set(re.findall(r"^(?:from|import) (\w+)", POST.read_text(encoding="utf-8"), re.MULTILINE))
    assert imports <= set(sys.stdlib_module_names)
