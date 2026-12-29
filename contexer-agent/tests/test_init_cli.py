"""`contexer init` prepares a project and optionally writes the gate workflow."""

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from contexer import __version__
from contexer.cli import app
from contexer.config.project import load_project_config


def test_init_node_project_with_ci_writes_a_valid_workflow(tmp_path: Path) -> None:
    web = tmp_path / "apps" / "web"
    web.mkdir(parents=True)
    (web / "package.json").write_text(json.dumps({"scripts": {"dev": "vite"}, "devDependencies": {"vite": "6"}}))
    result = CliRunner().invoke(app, ["init", "--dir", str(web), "--ci", "--repo-root", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert (web / ".contexer" / ".gitignore").exists()
    assert "vite" in result.output

    workflow = yaml.safe_load((tmp_path / ".github" / "workflows" / "contexer.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["gate"]["steps"]
    assert steps[-1]["uses"] == f"contexer-agent/contexer-agent@v{__version__}"  # the release this Contexer is, never a branch
    assert steps[-1]["with"]["working-directory"] == "apps/web"
    assert any(str(s.get("uses", "")).startswith("actions/setup-node@") for s in steps)
    assert not any("run" in s for s in steps)  # Contexer installs the Node dependencies itself
    assert workflow["permissions"] == {"contents": "read"}  # the job that runs the app; "status" posts (test_gate_token.py)


def test_init_ci_installs_nothing_its_files_cannot_satisfy(tmp_path: Path) -> None:
    """An npm project without a lockfile, a pnpm project and a Python project: none gets an install step.

    ``npm ci`` needs package-lock.json and a Python project has no package.json, so the job stopped before the
    gate ran. Contexer installs Node dependencies itself, with the package manager the lockfile names.
    """
    npm = tmp_path / "npm"
    npm.mkdir()
    (npm / "package.json").write_text(json.dumps({"scripts": {"dev": "vite"}, "devDependencies": {"vite": "6"}}))
    pnpm = tmp_path / "pnpm"
    pnpm.mkdir()
    (pnpm / "package.json").write_text(json.dumps({"scripts": {"dev": "vite"}}))
    (pnpm / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
    python = tmp_path / "python"
    python.mkdir()
    (python / "pyproject.toml").write_text("[project]\nname = 'api'\n")

    for project, uses_node in ((npm, True), (pnpm, True), (python, False)):
        result = CliRunner().invoke(app, ["init", "--dir", str(project), "--ci", "--repo-root", str(project)])
        assert result.exit_code == 0, result.output
        steps = yaml.safe_load((project / ".github" / "workflows" / "contexer.yml").read_text(encoding="utf-8"))["jobs"]["gate"]["steps"]
        runs = [s["run"] for s in steps if "run" in s]
        assert runs == (["corepack enable"] if project is pnpm else []), f"{project.name}: {runs}"  # no install command: Contexer runs it
        assert any("setup-node" in s.get("uses", "") for s in steps) is uses_node, project.name


def test_init_static_site_needs_no_node_setup(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<h1>hi</h1>")
    result = CliRunner().invoke(app, ["init", "--dir", str(tmp_path), "--ci", "--repo-root", str(tmp_path)])
    assert result.exit_code == 0, result.output
    text = (tmp_path / ".github" / "workflows" / "contexer.yml").read_text(encoding="utf-8")
    assert "setup-node" not in text and "working-directory: ." in text


def test_init_unknown_stack_writes_a_config_template(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'api'\n")
    result = CliRunner().invoke(app, ["init", "--dir", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "[app]" in (tmp_path / "contexer.toml").read_text(encoding="utf-8")


def test_init_writes_the_issue_workflow(tmp_path: Path) -> None:
    import yaml

    project = tmp_path / "apps" / "web"
    project.mkdir(parents=True)
    (project / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")
    result = CliRunner().invoke(app, ["init", "--dir", str(project), "--repo-root", str(tmp_path), "--issues"])
    assert result.exit_code == 0, result.output
    workflow = yaml.safe_load((tmp_path / ".github" / "workflows" / "contexer-issues.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["build"]  # the job in which the agent runs; "publish" is the other (SEC-10)
    assert "author_association" in job["if"]  # strangers' comments never start a job
    assert job["steps"][0]["with"]["persist-credentials"] is False  # the agent finds no token in .git/config
    assert job["steps"][1]["with"]["working-directory"] == "apps/web"
    assert workflow["concurrency"]["group"] == "contexer-issue-${{ github.event.issue.number }}"
    assert not (tmp_path / ".github" / "workflows" / "contexer.yml").exists()


def test_the_usage_guide_names_the_same_release_as_init() -> None:
    usage = (Path(__file__).parent.parent / "docs" / "usage.md").read_text(encoding="utf-8")
    own = re.findall(r"uses:\s*(contexer-agent/contexer-agent[\w/-]*)@(\S+)", usage)
    assert {name for name, _ in own} >= {"contexer-agent/contexer-agent", "contexer-agent/contexer-agent/status"}
    assert {ref for _, ref in own} == {f"v{__version__}"}  # every line: a release that bumps only one is caught here


# -- the workflow fits the project (#329) ------------------------------------------------------------

AUTH = """
[auth]
url = "/login"
steps = [
  { action = "fill", target = { label = "Email" }, value = '%s' },
  { action = "fill", target = { label = "Password" }, value = '%s' },
  { action = "click", target = { role = "button", name = "Sign in" } },
]
expect = [{ kind = "url", contains = "/dashboard" }]
"""


def _package(folder: Path, **extra: Any) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "package.json").write_text(json.dumps({"scripts": {"dev": "vite"}, **extra}), encoding="utf-8")


def _site(folder: Path, config: str = "") -> None:
    (folder / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")
    if config:
        (folder / "contexer.toml").write_text(config, encoding="utf-8")


def _init(project: Path, *args: str) -> str:
    result = CliRunner().invoke(app, ["init", "--dir", str(project), *args], env={"COLUMNS": "300"})
    assert result.exit_code == 0, result.output
    return result.output


def _gate(root: Path) -> dict[str, Any]:
    return yaml.safe_load((root / ".github" / "workflows" / "contexer.yml").read_text(encoding="utf-8"))["jobs"]["gate"]


def _runs(root: Path) -> list[str]:
    return [step["run"] for step in _gate(root)["steps"] if "run" in step]


def _sets_up_node(root: Path) -> bool:
    return any(str(step.get("uses", "")).startswith("actions/setup-node@") for step in _gate(root)["steps"])


def test_an_npm_project_gets_node_and_leaves_the_install_to_contexer(tmp_path: Path) -> None:
    _package(tmp_path)  # no lockfile: `npm ci` cannot run
    _init(tmp_path, "--ci", "--repo-root", str(tmp_path))
    assert _sets_up_node(tmp_path) and _runs(tmp_path) == []


@pytest.mark.parametrize(
    "lockfile, step", [("pnpm-lock.yaml", "corepack enable"), ("yarn.lock", "corepack enable"), ("bun.lock", "npm install --global bun")]
)
def test_another_package_manager_is_made_available_and_npm_ci_is_not_run(tmp_path: Path, lockfile: str, step: str) -> None:
    _package(tmp_path)
    (tmp_path / lockfile).write_text("", encoding="utf-8")
    _init(tmp_path, "--ci", "--repo-root", str(tmp_path))
    assert _sets_up_node(tmp_path) and _runs(tmp_path) == [step]


def test_a_python_project_gets_no_node_and_is_told_its_dependencies_need_a_step(tmp_path: Path) -> None:
    (tmp_path / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
    (tmp_path / "contexer.toml").write_text('[app]\nstart = "python -m uvicorn app:app --port {port}"\n', encoding="utf-8")
    out = _init(tmp_path, "--ci", "--repo-root", str(tmp_path))
    assert not _sets_up_node(tmp_path) and _runs(tmp_path) == []
    assert "Python dependencies" in out
    assert "# - run: pip install" in (tmp_path / ".github" / "workflows" / "contexer.yml").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "lockfile, command",
    [("package-lock.json", "npm ci"), ("", "npm install"), ("pnpm-lock.yaml", "pnpm install --frozen-lockfile")],
)
def test_with_install_off_the_job_installs_what_the_lockfile_names(tmp_path: Path, lockfile: str, command: str) -> None:
    """`[app] install = false`: Contexer installs nothing, so the job has to."""
    web = tmp_path / "web"
    _package(web)
    if lockfile:
        (web / lockfile).write_text("", encoding="utf-8")
    (web / "contexer.toml").write_text("[app]\ninstall = false\n", encoding="utf-8")
    _init(web, "--ci", "--repo-root", str(tmp_path))
    installs = [step for step in _gate(tmp_path)["steps"] if step.get("run") == command]
    assert [step["working-directory"] for step in installs] == ["web"]


def test_the_sign_in_names_come_from_secrets_and_no_value_is_shown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHOP_EMAIL", "value-from-the-environment")
    (tmp_path / ".env").write_text("CONTEXER_TEST_PASSWORD=value-from-dotenv\n", encoding="utf-8")
    _site(tmp_path, AUTH % ("${SHOP_EMAIL}", "written-out-${CONTEXER_TEST_PASSWORD}"))
    out = _init(tmp_path, "--ci", "--repo-root", str(tmp_path))
    assert _gate(tmp_path)["env"] == {
        "SHOP_EMAIL": "${{ secrets.SHOP_EMAIL }}",
        "CONTEXER_TEST_PASSWORD": "${{ secrets.CONTEXER_TEST_PASSWORD }}",
    }
    assert "SHOP_EMAIL, CONTEXER_TEST_PASSWORD" in out and "repository secret" in out
    text = out + (tmp_path / ".github" / "workflows" / "contexer.yml").read_text(encoding="utf-8")
    assert not [value for value in ("value-from-the-environment", "value-from-dotenv", "written-out") if value in text]


def test_a_workflow_that_is_already_there_is_left_and_its_missing_names_are_said(tmp_path: Path) -> None:
    _site(tmp_path)
    _init(tmp_path, "--ci", "--repo-root", str(tmp_path))
    before = _gate(tmp_path)
    _site(tmp_path, AUTH % ("${CONTEXER_TEST_EMAIL}", "${CONTEXER_TEST_PASSWORD}"))
    out = _init(tmp_path, "--ci", "--repo-root", str(tmp_path))
    assert _gate(tmp_path) == before
    assert "left unchanged" in out and "env:" in out and "CONTEXER_TEST_EMAIL, CONTEXER_TEST_PASSWORD" in out


def test_with_no_sign_in_there_is_no_env_block(tmp_path: Path) -> None:
    _site(tmp_path)
    out = _init(tmp_path, "--ci", "--repo-root", str(tmp_path))
    assert "env" not in _gate(tmp_path) and "repository secret" not in out


@pytest.mark.parametrize(
    "name", ["GITHUB_TOKEN", "github_pat", "GH_TOKEN", "ANTHROPIC_API_KEY", "PATH", "NODE_OPTIONS", "BASH_ENV", "HOME"]
)
def test_a_name_that_cannot_or_must_not_be_passed_is_said_and_not_written(tmp_path: Path, name: str) -> None:
    _site(tmp_path, AUTH % ("${CONTEXER_TEST_EMAIL}", "${" + name + "}"))
    out = _init(tmp_path, "--ci", "--repo-root", str(tmp_path))
    assert list(_gate(tmp_path)["env"]) == ["CONTEXER_TEST_EMAIL"]
    assert f"uses {name}," in out


@pytest.mark.parametrize("value", ["${A }}: x}", "${A-B}", "${1A}", "${A: b}", "${{ github.token }}", "${}", "${É}"])
def test_text_that_is_no_name_never_reaches_the_workflow(tmp_path: Path, value: str) -> None:
    _site(tmp_path, AUTH % (value, "${CONTEXER_TEST_PASSWORD}"))
    _init(tmp_path, "--ci", "--repo-root", str(tmp_path))
    assert _gate(tmp_path)["env"] == {"CONTEXER_TEST_PASSWORD": "${{ secrets.CONTEXER_TEST_PASSWORD }}"}


def test_a_name_yaml_reads_as_a_word_of_its_own_stays_a_name(tmp_path: Path) -> None:
    _site(tmp_path, AUTH % ("${ON}", "${NULL}"))
    _init(tmp_path, "--ci", "--repo-root", str(tmp_path))
    assert list(_gate(tmp_path)["env"]) == ["ON", "NULL"]


def _repository(path: Path) -> Path:
    subprocess.run(["git", "init", "--quiet", str(path)], check=True, capture_output=True)
    return path


def test_in_a_subfolder_the_workflow_goes_to_the_top_of_the_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    web = _repository(tmp_path) / "apps" / "my web #1"  # unquoted, YAML ends the value at the #
    _package(web)
    monkeypatch.chdir(web)
    result = CliRunner().invoke(app, ["init", "--ci", "--issues"])
    assert result.exit_code == 0, result.output
    assert not (web / ".github").exists()
    assert _gate(tmp_path)["steps"][-1]["with"]["working-directory"] == "apps/my web #1"
    issues = yaml.safe_load((tmp_path / ".github" / "workflows" / "contexer-issues.yml").read_text(encoding="utf-8"))
    assert issues["jobs"]["build"]["steps"][-1]["with"]["working-directory"] == "apps/my web #1"


@pytest.mark.parametrize("folder", ["José", "Íñigo", "日本"])  # one a Western code page misreads, one it cannot read
def test_a_folder_with_letters_beyond_ascii_is_found_in_its_repository(tmp_path: Path, folder: str) -> None:
    root = tmp_path / folder
    root.mkdir()
    web = _repository(root) / "wéb"
    _package(web)
    _init(web, "--ci")
    assert _gate(root)["steps"][-1]["with"]["working-directory"] == "wéb"


def test_a_workspace_folder_takes_the_package_manager_of_its_repository(tmp_path: Path) -> None:
    web = _repository(tmp_path) / "apps" / "web"
    _package(web)
    (tmp_path / "pnpm-lock.yaml").write_text("", encoding="utf-8")
    (tmp_path / "pnpm-workspace.yaml").write_text("packages: ['apps/*']\n", encoding="utf-8")
    out = _init(web, "--ci")
    assert _runs(tmp_path) == ["corepack enable"]
    said = "".join(out.replace("\\", "/").split())  # a long path breaks the line anywhere, so spaces are not compared
    for words in ("pnpm install --frozen-lockfile", "apps/web", "whole workspace", "can change files above"):
        assert words.replace(" ", "") in said, out


@pytest.mark.parametrize("name, hint", [("Pipfile", "pipenv"), ("setup.py", "pip install .")])
def test_other_python_projects_are_told_about_their_dependencies(tmp_path: Path, name: str, hint: str) -> None:
    (tmp_path / name).write_text("", encoding="utf-8")
    out = _init(tmp_path, "--ci", "--repo-root", str(tmp_path))
    assert "Python dependencies" in out and hint in (tmp_path / ".github" / "workflows" / "contexer.yml").read_text(encoding="utf-8")


def test_the_issue_workflow_gets_no_sign_in_and_init_says_why(tmp_path: Path) -> None:
    """Its build job runs the coding agent and the code it writes, and both could read the job's environment."""
    _site(tmp_path, AUTH % ("${CONTEXER_TEST_EMAIL}", "${CONTEXER_TEST_PASSWORD}"))
    out = _init(tmp_path, "--issues", "--repo-root", str(tmp_path))
    text = (tmp_path / ".github" / "workflows" / "contexer-issues.yml").read_text(encoding="utf-8")
    assert "CONTEXER_TEST_PASSWORD" not in text
    assert "CONTEXER_TEST_EMAIL, CONTEXER_TEST_PASSWORD" in out and "coding agent" in out


def test_repo_root_wins_over_the_repository(tmp_path: Path) -> None:
    web = _repository(tmp_path) / "sub" / "web"
    _package(web)
    _init(web, "--ci", "--repo-root", str(tmp_path / "sub"))
    assert _gate(tmp_path / "sub")["steps"][-1]["with"]["working-directory"] == "web"
    assert not (tmp_path / ".github").exists()


def test_a_folder_named_like_an_expression_is_refused(tmp_path: Path) -> None:
    web = tmp_path / "${{ github.token }}"
    _package(web)
    result = CliRunner().invoke(app, ["init", "--dir", str(web), "--ci", "--repo-root", str(tmp_path)])
    assert result.exit_code == 2 and not (tmp_path / ".github").exists()


def test_the_start_command_of_the_project_is_the_one_shown(tmp_path: Path) -> None:
    (tmp_path / "contexer.toml").write_text('[app]\nstart = "python serve.py --port {port}"\n', encoding="utf-8")
    out = _init(tmp_path)
    assert "python serve.py --port {port}" in out
    assert "Don't know how to start" not in out and "First" not in out


def test_a_start_command_wins_over_the_static_site(tmp_path: Path) -> None:
    _site(tmp_path, '[app]\nstart = "go run . {port}"\n')
    out = _init(tmp_path)
    assert "go run . {port}" in out and "Static site" not in out


def test_a_configuration_that_cannot_be_read_stops_init_before_it_writes(tmp_path: Path) -> None:
    _site(tmp_path, "[apps]\nstart = 1\n")
    result = CliRunner().invoke(app, ["init", "--dir", str(tmp_path), "--ci", "--repo-root", str(tmp_path)])
    assert result.exit_code == 3 and "[app]" in result.output
    assert not (tmp_path / ".github").exists() and not (tmp_path / ".contexer").exists()


# -- what puts the app's data back (#537) ------------------------------------------------------------


@pytest.mark.parametrize(
    ("files", "runs"),
    [
        ({"server.py": "import sys\nport = int(sys.argv[1])\n"}, "{python} reset_data.py"),
        ({"manage.py": "", "package.json": '{"name": "x"}'}, "{python} reset_data.py"),  # Django that builds its styles with Node
        ({"package.json": '{"name": "x"}'}, "npm run db:reset"),
        ({"server.js": "require('http').createServer().listen(process.env.PORT)\n"}, "node reset_data.js"),
        ({"go.mod": "module x\n", "main.go": "package main\n"}, "go run ./reset_data"),
        ({"index.php": "<?php"}, "php reset_data.php"),
        ({"app.rb": "require 'sinatra'\n"}, "ruby reset_data.rb"),
    ],
    ids=["Python", "Django", "Node", "one Node file", "Go", "PHP", "Ruby"],
)
def test_the_file_init_writes_has_a_reset_to_uncomment(tmp_path: Path, files: dict[str, str], runs: str) -> None:
    """The first correct app of a new user that kept data failed, and nothing had named the setting. In the language of the
    start line above it: a Go project was shown `py reset_data.py`."""
    for name, held in files.items():
        (tmp_path / name).write_text(held, encoding="utf-8")
    out = _init(tmp_path)
    config = tmp_path / "contexer.toml"
    text = config.read_text(encoding="utf-8")
    [(example, command)] = re.findall(r'^# (reset = "(.+)")$', text, re.MULTILINE)
    [program] = re.findall(r'^# start = "(\w+) ', text, re.MULTILINE)  # with the name Python has here
    assert command == runs.format(python=program) and "before each check" in text
    assert load_project_config(tmp_path).app.reset is None  # a comment: a command that is not there would stop every check
    assert "reset" not in out  # said once, in the file
    config.write_text(text.replace(f"# {example}", example), encoding="utf-8")
    assert load_project_config(tmp_path).app.reset == command


@pytest.mark.parametrize("config", ["", '[app]\nstart = "python serve.py {port}"\n'], ids=["detected", "a start command"])
def test_init_names_the_reset_among_the_next_steps_when_it_writes_no_file(tmp_path: Path, config: str) -> None:
    _package(tmp_path)
    if config:
        _site(tmp_path, config)  # with a start command the app is that command, though there is a page beside it
    out = _init(tmp_path)
    assert "[app] reset in contexer.toml" in out and 'reset = "npm run db:reset"' in out
    assert out.index("Then") < out.index("[app] reset") < out.index("Later")
    assert (tmp_path / "contexer.toml").exists() is bool(config)  # and it wrote none for it


@pytest.mark.parametrize("there", [False, True], ids=["writes a workflow", "finds one"])
@pytest.mark.parametrize("detected", [False, True], ids=["writes contexer.toml", "needs none"])
def test_init_with_a_workflow_names_the_reset_once_all_the_same(tmp_path: Path, detected: bool, there: bool) -> None:
    """In the file it wrote, or else among the next steps: whether it also wrote a workflow says nothing of that."""
    if detected:
        _package(tmp_path)
    else:
        (tmp_path / "server.py").write_text("import sys\nport = int(sys.argv[1])\n", encoding="utf-8")
    workflow = tmp_path / ".github" / "workflows" / "contexer.yml"
    if there:
        workflow.parent.mkdir(parents=True)
        workflow.write_text("name: mine\n", encoding="utf-8")
    out = _init(tmp_path, "--ci", "--repo-root", str(tmp_path))
    config = tmp_path / "contexer.toml"
    assert workflow.is_file() and (workflow.read_text(encoding="utf-8") == "name: mine\n") is there
    assert ("[app] reset in contexer.toml" in out) is detected
    assert (config.exists() and "# reset = " in config.read_text(encoding="utf-8")) is not detected


def test_init_says_nothing_of_a_reset_for_a_static_site_or_when_there_is_one(tmp_path: Path) -> None:
    site, app_with_one = tmp_path / "site", tmp_path / "app"
    site.mkdir()
    _site(site)
    _package(app_with_one)
    (app_with_one / "contexer.toml").write_text('[app]\nreset = "npm run seed"\n', encoding="utf-8")
    assert "reset" not in _init(site) and not (site / "contexer.toml").exists()
    assert "reset" not in _init(app_with_one)
