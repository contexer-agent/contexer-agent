"""The merge gate's token stays out of the process that starts the project's app.

An app runs as the same user as Contexer and can read Contexer's environment (``/proc/<pid>/environ``). With
``statuses: write`` in it, a pull request's code could post its own passing ``contexer/acceptance``. So the
replay holds no token and ``status/post.py`` posts afterwards: in a job of its own in the workflow ``contexer
init --ci`` writes, in a later step of the same job for a workflow with one job.
"""

from __future__ import annotations

import contextlib
import http.client
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.error
from collections.abc import Iterator
from email.message import Message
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

SHA = "${{ github.event.pull_request.head.sha || github.sha }}"  # the head of a pull request, not its merge commit


def _without_description(inputs: dict[str, Any]) -> dict[str, Any]:
    return {name: {k: v for k, v in one.items() if k != "description"} for name, one in inputs.items()}


def test_the_step_that_replays_holds_no_token_and_posts_nothing() -> None:
    replay = dict(next(step for step in _steps() if step.get("id") == "gate"))
    script = replay.pop("run")
    assert "--github" not in script and "${{" not in script
    assert replay == {  # whole: a `continue-on-error` here would make a refused replay a green job
        "name": "Replay approved contracts",
        "id": "gate",
        "shell": "bash",
        "working-directory": "${{ inputs.working-directory }}",
        # Empty, not left out: a token set for the whole job or workflow would be inherited.
        "env": {"GITHUB_TOKEN": "", "GH_TOKEN": "", "CONTEXER_GITHUB_TOKEN": "", "CONTEXER_URL": "${{ inputs.url }}"},
    }


def test_the_step_that_posts_is_the_only_one_given_the_token_and_always_runs_after_the_replay() -> None:
    steps = _steps()
    holders = [i for i, step in enumerate(steps) if "github-token" in json.dumps(step) or "github.token" in json.dumps(step)]
    replay = next(i for i, step in enumerate(steps) if step.get("id") == "gate")
    assert len(holders) == 1 and holders[0] > replay
    post = dict(steps[holders[0]])
    lines = post.pop("run").strip().splitlines()
    assert lines[-1] == '"$python" -I "${{ github.action_path }}/status/post.py"'
    assert post == {
        "name": "Post the commit status",
        "if": "always() && inputs.post-status == 'true'",
        "shell": "bash",
        "env": {
            "GITHUB_TOKEN": "${{ inputs.github-token }}",
            "CONTEXER_OUTCOME": "${{ steps.gate.outputs.outcome }}",
            "CONTEXER_DESCRIPTION": "${{ steps.gate.outputs.description }}",
            "CONTEXER_RESULT": "${{ steps.gate.outcome }}",  # the runner's own word, not a file
            "CONTEXER_SHA": SHA,
            "BASH_ENV": "",  # a script the app named there would run in this step
        },
    }


def test_the_action_keeps_its_inputs_and_its_outputs_never_say_pass_for_a_step_that_failed() -> None:
    action = _yaml(REPO / "action.yml")
    assert _without_description(action["inputs"]) == {
        "working-directory": {"default": "."},
        "url": {"default": ""},
        "post-status": {"default": "true"},
        "github-token": {"default": "${{ github.token }}"},
        "python-version": {"default": "3.12"},
        "upload-traces": {"default": "false"},
    }
    # The app can write outcome=pass and kill the step's shell. With `continue-on-error` in the caller's workflow
    # the job then ends well, so the output itself must not say pass.
    forged = "steps.gate.outputs.outcome == 'pass' && steps.gate.outcome != 'success'"
    assert {name: one["value"] for name, one in action["outputs"].items()} == {
        "outcome": f"${{{{ ({forged}) && 'error' || steps.gate.outputs.outcome || 'error' }}}}",
        "description": f"${{{{ !({forged}) && steps.gate.outputs.description || '' }}}}",
    }


def test_the_browser_is_cached_before_the_app_can_change_it() -> None:
    steps = _steps()
    names = [str(step.get("name")) for step in steps]
    order = [names.index(n) for n in ("Restore Chromium", "Install Chromium", "Save Chromium", "Replay approved contracts")]
    assert order == sorted(order)
    restore, save = steps[order[0]], steps[order[2]]
    assert restore["uses"].startswith("actions/cache/restore@") and save["uses"].startswith("actions/cache/save@")
    assert save["if"] == "steps.chromium.outputs.cache-hit != 'true'" and restore["id"] == "chromium"
    assert restore["with"] == save["with"]
    # A key of its own: what the older action saved at the end of a job may have been changed by an app.
    assert restore["with"]["key"].startswith("contexer-gate-chromium-")
    assert not any(str(step.get("uses")).startswith("actions/cache@") for step in steps)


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
    env = dict(os.environ) | dict.fromkeys(WRITERS, "t0ken")  # set for the whole job, as a workflow can
    env |= {k: v for k, v in _step("Replay approved contracts")["env"].items() if "${{" not in v}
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


def test_a_token_set_for_the_whole_job_does_not_reach_contexer(tmp_path: Path) -> None:
    code, _, _ = _replay(tmp_path, 'env > seen.txt\n' + _said("pass", verified=1) + "exit 0\n")
    seen = (tmp_path / "seen.txt").read_text(encoding="utf-8", errors="replace")
    assert code == 0 and "RUNNER_TEMP=" in seen and "t0ken" not in seen


@pytest.mark.parametrize("there", ["python", "python3"])
def test_the_step_that_posts_finds_a_python(tmp_path: Path, there: str) -> None:
    """When setting Python up failed there may be only the machine's python3, and an error is still to be posted."""
    bash = _bash()
    if bash is None or sys.platform == "win32":  # Git's bash adds folders of its own to the PATH
        pytest.skip("needs a PATH with one folder")
    (tmp_path / there).write_text(f'#!{bash}\necho "{there} $1"\n', encoding="utf-8", newline="\n")
    (tmp_path / there).chmod(0o755)
    done = subprocess.run(
        [bash, "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", _step("Post the commit status")["run"].replace("${{ github.action_path }}", ".")],
        env={"PATH": str(tmp_path)}, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert done.stdout.strip() == f"{there} -I", done.stderr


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
        ("pass", "skipped", "error"),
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


def test_what_cannot_be_printed_is_left_out_of_the_description(api: _Api) -> None:
    script = _script()
    assert script.decide("fail", "failure", "a\0b\x1b[31m c\nd\u2028e") == ("failure", "a b [31m c d e")


def _script() -> Any:
    spec = importlib.util.spec_from_file_location("gate_status_post", POST)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Line:
    """A stand-in for the way to GitHub: what each try gets, and how long the script waited."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *answers: int | Exception) -> None:
        self.answers, self.timeouts, self.waits = list(answers), [], []
        self.script = _script()
        monkeypatch.setattr(self.script.time, "sleep", self.waits.append)
        monkeypatch.setattr(self.script.urllib.request, "build_opener", lambda *_handlers: self)
        for name, value in {
            "GITHUB_TOKEN": "t0ken", "GITHUB_REPOSITORY": "acme/shop", "CONTEXER_SHA": "a" * 40,
            "GITHUB_API_URL": "https://api.example", "CONTEXER_OUTCOME": "fail", "CONTEXER_RESULT": "failure",
        }.items():  # fmt: skip
            monkeypatch.setenv(name, value)

    def open(self, request: Any, timeout: float | None = None) -> Any:
        self.timeouts.append(timeout)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if answer >= 300:
            raise urllib.error.HTTPError(request.full_url, answer, "no", Message(), None)
        return contextlib.nullcontext()


@pytest.mark.parametrize("first", [500, 503, 429, urllib.error.URLError("reset"), TimeoutError(), http.client.RemoteDisconnected("")])
def test_a_passing_trouble_is_tried_again(monkeypatch: pytest.MonkeyPatch, first: int | Exception) -> None:
    line = _Line(monkeypatch, first, first, 201)
    assert line.script.main() == 0
    assert len(line.waits) == 2 and 0 < sum(line.waits) <= 15


@pytest.mark.parametrize("trouble", [502, urllib.error.URLError("Bearer t0ken"), OSError("t0ken")])
def test_after_three_tries_it_is_said_without_the_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], trouble: int | Exception
) -> None:
    line = _Line(monkeypatch, *[trouble] * 5)
    assert line.script.main() == 1
    said = "".join(capsys.readouterr())
    assert len(line.timeouts) == 3 and "not posted" in said and "t0ken" not in said


@pytest.mark.parametrize("answer", [401, 403, 404, 422])
def test_a_refusal_is_not_tried_again(monkeypatch: pytest.MonkeyPatch, answer: int) -> None:
    line = _Line(monkeypatch, answer)
    assert line.script.main() == 1 and line.waits == []


def test_each_try_has_a_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    line = _Line(monkeypatch, 201)
    line.script.main()
    [limit] = line.timeouts
    assert limit is not None and 0 < limit <= 30


@pytest.mark.parametrize("address", ["nonsense", "http://[bad", "http://a b"])
def test_an_address_that_cannot_be_used_is_said_without_a_traceback(api: _Api, address: str) -> None:
    done = _post(api, CONTEXER_OUTCOME="fail", CONTEXER_RESULT="failure", GITHUB_API_URL=address)
    assert done.returncode == 1 and "not posted" in done.stdout and done.stderr == ""


def test_the_script_and_contexer_agree_on_the_status() -> None:
    """post.py stands alone (the job that holds the token installs nothing), so it repeats these two."""
    script = _script()
    assert script.CONTEXT == STATUS_CONTEXT and script.STATES == reporting._STATES


# -- the workflow with two jobs ---------------------------------------------------------------------------


def _written(tmp_path: Path) -> dict[str, Any]:
    (tmp_path / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")
    result = CliRunner().invoke(app, ["init", "--dir", str(tmp_path), "--ci", "--repo-root", str(tmp_path)])
    assert result.exit_code == 0, result.output
    return _yaml(tmp_path / ".github" / "workflows" / "contexer.yml")


def _workflow(which: str, tmp_path: Path) -> dict[str, Any]:
    return _written(tmp_path) if which == "init" else _yaml(REPO / ".github" / "workflows" / "acceptance-gate.yml")


def _status_job(uses: str, *, checkout: bool) -> dict[str, Any]:
    """The whole job: a step, a permission or a `continue-on-error` more is a difference."""
    own = _yaml(REPO / ".github" / "workflows" / "acceptance-gate.yml")["jobs"]["gate"]["steps"][0]["uses"]
    return {
        "needs": "gate",
        "if": "always()",
        "runs-on": "ubuntu-latest",
        "timeout-minutes": 5,
        "permissions": {"contents": "read", "statuses": "write"} if checkout else {"statuses": "write"},
        "steps": [
            *([{"uses": own, "with": {"persist-credentials": False}}] if checkout else []),
            {
                "uses": uses,
                "with": {
                    "result": "${{ needs.gate.result }}",
                    "outcome": "${{ needs.gate.outputs.outcome }}",
                    "description": "${{ needs.gate.outputs.description }}",
                },
            },
        ],
    }


def test_the_job_that_can_write_runs_nothing_of_the_project(tmp_path: Path) -> None:
    release = f"contexer-agent/contexer-agent/status@v{__version__}"
    assert _workflow("init", tmp_path)["jobs"]["status"] == _status_job(release, checkout=False)
    assert _workflow("own", tmp_path)["jobs"]["status"] == _status_job("./status", checkout=True)


@pytest.mark.parametrize("which", ["init", "own"])
def test_the_job_that_runs_the_app_can_only_read_and_fails_with_the_gate(which: str, tmp_path: Path) -> None:
    workflow = _workflow(which, tmp_path)
    gate = workflow["jobs"]["gate"]
    assert set(workflow["jobs"]) == {"gate", "status"}
    assert workflow["permissions"] == {"contents": "read"} and "permissions" not in gate
    assert gate["outputs"] == {name: f"${{{{ steps.contexer.outputs.{name} }}}}" for name in ("outcome", "description")}
    assert gate["steps"][-1]["id"] == "contexer" and gate["steps"][-1]["with"]["post-status"] == "false"
    assert "continue-on-error" not in json.dumps(gate)


def test_the_status_action_passes_its_inputs_as_environment_and_installs_nothing() -> None:
    action = _yaml(REPO / "status" / "action.yml")
    assert _without_description(action["inputs"]) == {
        "result": {"required": True},
        "outcome": {"default": ""},
        "description": {"default": ""},
        "github-token": {"default": "${{ github.token }}"},
    }
    assert action["runs"] == {
        "using": "composite",
        "steps": [
            {
                "name": "Post the commit status",
                "shell": "bash",
                "env": {
                    "GITHUB_TOKEN": "${{ inputs.github-token }}",
                    "CONTEXER_OUTCOME": "${{ inputs.outcome }}",
                    "CONTEXER_DESCRIPTION": "${{ inputs.description }}",
                    "CONTEXER_RESULT": "${{ inputs.result }}",
                    "CONTEXER_SHA": SHA,
                },
                "run": 'python3 -I "${{ github.action_path }}/post.py"',
            }
        ],
    }
    assert POST == REPO / "status" / "post.py" and POST.is_file()  # beside that action.yml
    imports = set(re.findall(r"^(?:from|import) (\w+)", POST.read_text(encoding="utf-8"), re.MULTILINE))
    assert imports <= set(sys.stdlib_module_names)
