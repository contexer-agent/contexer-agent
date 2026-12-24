"""`contexer init` prepares a project and optionally writes the gate workflow."""

import json
from pathlib import Path

import yaml
from typer.testing import CliRunner

from contexer import __version__
from contexer.cli import app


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
    assert not any("run" in s for s in steps)  # Contexer installs the Node dependencies itself
    assert workflow["permissions"]["statuses"] == "write"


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
        assert runs == [], f"{project.name}: {runs}"  # no install command: a lockfile may be missing or of another manager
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
    assert f"uses: contexer-agent/contexer-agent@v{__version__}" in usage and "@main" not in usage
