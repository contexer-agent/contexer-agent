"""``contexer init``: set a project up for contracts, and optionally for the CI gate and for issues."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.console import Console

from contexer import __version__
from contexer.appserver.detect import StartPlanError, node_install, plan_start, start_advice, start_port_hint
from contexer.appserver.startline import example_reset, example_start
from contexer.cli import term
from contexer.cli.gate_cli import compiler_llm
from contexer.cli.live_server import settle_live_servers
from contexer.cli.run_resources import agent_not_installed, choose_agent
from contexer.cli.term import escape
from contexer.config.ci_secrets import ci_secret_names
from contexer.config.project import CONFIG_FILE, AgentSettings, AppSettings, ProjectConfigError, load_project_config
from contexer.contract.history import git_root
from contexer.contract.store import ensure_contexer_dir
from contexer.workflow.inspector import RepositoryInspector
from contexer.workflow.static_site import MoreThanFiles

WORKFLOW_PATH = Path(".github") / "workflows" / "contexer.yml"
ISSUES_WORKFLOW_PATH = Path(".github") / "workflows" / "contexer-issues.yml"
# The workflows name the release this Contexer is, never a branch: a repository gets a change to the
# actions when it moves to a new release, not on every merge to main.
ACTION_REF = f"v{__version__}"

WORKFLOW = """\
# Contexer acceptance gate: replays every approved contract in .contexer/contracts
# against the pull request and posts a contexer/acceptance commit status.
# Make that status a required check to block merges until behaviour is proven.
# In a pull request the gate also compares the contracts and contexer.toml with the base
# branch, which it fetches itself: a change to what defines done is named and needs action.
# (With `persist-credentials: false` in a private repository, add `fetch-depth: 0`.)
#
# Two jobs. "gate" runs the app, with a token that can only read. "status" holds the token that posts the
# status and runs nothing of this repository. The result still comes from the job the app ran in, so code
# written to deceive the gate can falsify it: review the change as well. On runners of your own, use ones
# that are thrown away after a job, and never put `continue-on-error` on the gate.
name: Contexer acceptance gate

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  gate:
    outputs:
      outcome: ${{{{ steps.contexer.outputs.outcome }}}}
      description: ${{{{ steps.contexer.outputs.description }}}}
    runs-on: ubuntu-latest
    timeout-minutes: 20
{env}    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
{setup}      - uses: contexer-agent/contexer-agent@__REF__
        with:
          working-directory: {working_directory}
          post-status: "false"
        id: contexer

  status:
    needs: gate
    if: always()  # a gate that crashed or was cancelled is posted as an error
    runs-on: ubuntu-latest
    timeout-minutes: 5
    permissions:
      statuses: write
    steps:
      - uses: contexer-agent/contexer-agent/status@__REF__
        with:
          result: ${{{{ needs.gate.result }}}}
          outcome: ${{{{ needs.gate.outputs.outcome }}}}
          description: ${{{{ needs.gate.outputs.description }}}}
""".replace("__REF__", ACTION_REF)

# Node only, and no install step: Contexer installs the dependencies itself, with the package manager the
# lockfile names. `npm ci` needs a package-lock.json, and a pnpm or Python project may have none.
NODE_SETUP = """\
      - uses: actions/setup-node@820762786026740c76f36085b0efc47a31fe5020 # v7.0.0
        with:
          node-version: "22"
"""

# How a package manager the runner may not have gets on its PATH. npm comes with Node.
_MANAGER_SETUP = {"pnpm": "corepack enable", "yarn": "corepack enable", "bun": "npm install --global bun"}

PYTHON_SETUP = """\
      # Contexer does not install this project's Python dependencies. Install them here, on the Python
      # the gate uses, for example:
      # - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
      #   with:
      #     python-version: "3.12"
      # - run: {install}
      #   working-directory: {working_directory}
"""
# What says a project is Python, and the install its comment shows for it. The first one there wins.
_PYTHON_INSTALLS = {
    "requirements.txt": "pip install -r requirements.txt",
    "Pipfile": "pip install pipenv && pipenv install --system",
    "pyproject.toml": "pip install .",
    "setup.py": "pip install .",
    "manage.py": "pip install -r requirements.txt",
}
# Names YAML can read as a value of their own (`NO: ...`): written in quotes.
_YAML_WORDS = frozenset({"y", "n", "yes", "no", "on", "off", "true", "false", "null"})


ISSUES_WORKFLOW = """\
# Contexer picks up GitHub issues.
#
#  1. Label an issue "contexer": Contexer drafts the checks that define done and posts them on it.
#  2. Someone with write access replies "/contexer approve": a coding agent builds it, Contexer
#     proves every check in a real browser and opens a pull request that closes the issue.
#
# Before the first run:
#  - Add the coding agent's model key as a repository secret. OPENROUTER_API_KEY works with
#    OpenCode and free models; use ANTHROPIC_API_KEY with agent: claude-code, or OPENAI_API_KEY
#    with agent: codex.
#  - Settings > Actions > General: allow GitHub Actions to create pull requests.
#  - The publish job pushes with the job's own token, so the pull request starts no workflow.
#    Keep it so. A personal or app token there makes the push and the pull request start your
#    push and pull_request workflows, and they run the agent's unreviewed change with this
#    repository's secrets: package scripts, dependencies, Makefiles and test configuration too.
#    To run your CI on such a pull request, read the change first, then close and reopen it.
#    Keep the secrets that matter in an environment with required reviewers, so a job waits
#    for a person before it gets them.
#
# Two jobs. "build" is where the app and the coding agent run: its token can only read, so nothing
# there can push or comment, and it holds the model key. It leaves the checks, or the change as a
# patch, as an artifact. "publish" holds the write token and no model key, and runs nothing from
# this repository: it reads who approved what from the issue again, refuses a change that touches
# .github/ or a contract other than the approved one, names the files your CI would run (package
# scripts, lockfiles, build files) in the pull request and on the issue, pushes the branch and
# opens the pull request. Contexer comments once the build has ended, not while it runs.
name: Contexer issues

on:
  issues:
    types: [labeled]
  issue_comment:
    types: [created]

# Each job names what it may do.
permissions: {{}}

concurrency:
  group: contexer-issue-${{{{ github.event.issue.number }}}}

jobs:
  build:
    if: >-
      (github.event_name == 'issues' && github.event.label.name == 'contexer') ||
      (github.event_name == 'issue_comment' && !github.event.issue.pull_request &&
       startsWith(github.event.comment.body, '/contexer') &&
       contains(fromJSON('["OWNER", "MEMBER", "COLLABORATOR"]'), github.event.comment.author_association))
    runs-on: ubuntu-latest
    timeout-minutes: 60
    permissions:
      contents: read
      issues: read
    env:
      OPENROUTER_API_KEY: ${{{{ secrets.OPENROUTER_API_KEY }}}}
    outputs:
      command: ${{{{ steps.contexer.outputs.command }}}}
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: contexer-agent/contexer-agent/issue@__REF__
        id: contexer
        with:
          agent: opencode
          working-directory: {working_directory}
          hand-over: true

  publish:
    needs: build
    # Also after a build that did not pass (it still opens a draft), never after one that had nothing to do.
    if: ${{{{ !cancelled() && needs.build.outputs.command != '' && needs.build.outputs.command != 'ignore' }}}}
    runs-on: ubuntu-latest
    timeout-minutes: 10
    permissions:
      contents: write
      issues: write
      pull-requests: write
    steps:
      # The default branch as it is, to commit onto. The change is never checked out here.
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: contexer-agent/contexer-agent/issue/publish@__REF__
        with:
          working-directory: {working_directory}
""".replace("__REF__", ACTION_REF)


def gate_workflow(project: Path, app: AppSettings, working_directory: str, secrets: list[str]) -> str:
    """The gate's workflow for ``project``: what its files need set up, and its sign-in names from repository secrets.

    ``secrets`` are names ``ci_secret_names`` let through; ``working_directory`` is already a YAML value.
    """
    setup = ""
    node = node_install(project)
    if node is not None:
        manager, install, _ = node
        setup += NODE_SETUP
        if manager in _MANAGER_SETUP:
            setup += f"      - run: {_MANAGER_SETUP[manager]}\n"
        if not app.install:  # Contexer was told not to, so the job does
            setup += f"      - run: {install}\n        working-directory: {working_directory}\n"
    if python := _python_install(project):
        setup += PYTHON_SETUP.format(working_directory=working_directory, install=python)
    env = ""
    if secrets:
        lines = [f"      {json.dumps(n) if n.lower() in _YAML_WORDS else n}: ${{{{ secrets.{n} }}}}\n" for n in secrets]
        env = "    env: # what the [auth] sign-in types; GitHub gives no secret to a pull request from a fork\n" + "".join(lines)
    return WORKFLOW.format(env=env, setup=setup, working_directory=working_directory)


def _python_install(project: Path) -> str | None:
    """An example of the install a Python project needs; None when the project is not one."""
    return next((install for name, install in _PYTHON_INSTALLS.items() if (project / name).is_file()), None)


def _yaml_folder(folder: str) -> str:
    """A folder of the repository as a YAML value. One that holds a GitHub expression would be evaluated: refused."""
    if "${{" in folder:
        raise typer.BadParameter("the project's folder has '${{' in its name, which GitHub Actions would evaluate; rename it")
    return folder if folder == "." else json.dumps(folder, ensure_ascii=False)


def _workflow_root(project: Path, given: Path | None) -> Path:
    """Where ``.github/`` belongs: ``--repo-root``, else the top of the git repository, the one place GitHub reads."""
    if given is not None:
        return given.resolve()
    here = Path.cwd().resolve()
    return git_root(project) or (here if project.is_relative_to(here) else project)


def init(
    project_dir: Path = typer.Option(Path("."), "--dir", "-d", help="Project directory.", file_okay=False),
    ci: bool = typer.Option(False, "--ci", help="Also write a GitHub Actions workflow for the gate."),
    issues: bool = typer.Option(False, "--issues", help="Also write a workflow that builds labelled issues into pull requests."),
    repo_root: Path | None = typer.Option(
        None, "--repo-root", help="Repository root, for the workflow file (default: the top of the git repository)."
    ),
    agent: str | None = typer.Option(
        None, "--agent", help="Also set up a coding agent you work in (MCP server, stop hook, a deny rule for .contexer/, instructions): claude-code, codex or opencode."
    ),
) -> None:
    """Detect how the app starts, prepare .contexer/, and add the merge gate (--ci), the issue workflow (--issues)
    or set up the coding agent you work in (--agent)."""
    from contexer.integrations.agent_setup import AGENTS

    if agent is not None and agent not in AGENTS:
        raise typer.BadParameter(f"'{agent}' is not an agent Contexer knows. Choose one of: {', '.join(AGENTS)}.", param_hint="--agent")
    console = Console()
    project = project_dir.resolve()
    try:
        config = load_project_config(project)
    except ProjectConfigError as exc:
        term.error(console, "Nothing was set up", str(exc), f"correct {CONFIG_FILE}, then run this again.", 3)
        raise typer.Exit(code=3) from None
    context = RepositoryInspector().inspect(project)
    ensure_contexer_dir(project)
    term.header(console, "init", project.name)
    console.print(f"{term.mark('pass')} Prepared {escape(term.path(project / '.contexer'))} [dim](commit its contracts/ folder)[/]")

    startable, template = True, False
    if config.app.start:
        # As it is written, {port} and all: the port is chosen at each start.
        console.print(f"{term.mark('pass')} {CONFIG_FILE} says how the app starts: [bold]{escape(config.app.start)}[/]", highlight=False)
        if hint := start_port_hint(config.app):
            term.note(console, "warn", escape(hint))
    elif context.is_static_site:
        console.print(f"{term.mark('pass')} Static site: Contexer will serve the files itself")
    else:
        try:
            plan = plan_start(project, config.app, more=context.more_than_files)
            console.print(f"{term.mark('pass')} Detected {escape(plan.framework)}: Contexer will run [bold]{escape(plan.display)}[/]")
        except StartPlanError as exc:
            startable = False
            term.note(console, "warn", escape(exc.why))
            template = _write_config_template(project, console, context.more_than_files)

    settle_live_servers(console, project, None, ask=False)

    node = node_install(project)
    if node is not None and node[2] != project and config.app.install:
        manager, install, top = node
        term.note(
            console,
            "warn",
            f"This app is in the {manager} workspace of {escape(term.path(top))}. When node_modules is missing, Contexer runs "
            f"`{install}` in {escape(term.path(project))}. That installs the whole workspace and can change files above the "
            "project folder, which Contexer does not put back",
        )

    if ci or issues:
        root = _workflow_root(project, repo_root)
        try:
            working_directory = _yaml_folder(project.relative_to(root).as_posix())
        except ValueError:
            raise typer.BadParameter(f"{project} is not inside the repository root {root}") from None
        secrets, refused = ci_secret_names(config.auth)
        if ci:
            wrote = _write_workflow(console, root / WORKFLOW_PATH, gate_workflow(project, config.app, working_directory, secrets))
            _say_what_the_gate_needs(console, project, secrets, refused, wrote=wrote)
        if issues:
            _write_workflow(console, root / ISSUES_WORKFLOW_PATH, ISSUES_WORKFLOW.format(working_directory=working_directory))
            console.print(
                "  [dim]Add your model key as a repository secret and allow Actions to create pull requests; "
                "the file says how.[/]"
            )
            if secrets:
                term.note(
                    console,
                    "warn",
                    f"The issue workflow is not given {', '.join(secrets)}: its build job runs the coding agent and the code it writes, "
                    "which could read them. Its signed-in checks cannot pass there",
                )

    if agent is not None:
        _set_up_agent(console, project, agent)

    console.print()
    rows = [] if startable else [("First", escape(start_advice(project, context.more_than_files)))]
    rows += [("" if n else "Needs", escape(needed)) for n, needed in enumerate(_missing_for_a_run(project, config.agent))]
    rows += [
        ("Then", 'contexer run "<what must be true>" [dim]· draft checks, approve them, have your agent build it[/]'),
        ("Data", "" if template or config.app.reset or (context.is_static_site and not config.app.start) else escape(_when_it_saves(project))),
        ("Later", "contexer verify --all [dim]· replay every approved check, with no model[/]"),
    ]
    term.fields(console, rows, indent=0)


def _missing_for_a_run(project: Path, agent: AgentSettings) -> list[str]:
    """What `contexer run` would refuse to start without on this computer: a coding agent, and a model that drafts the checks."""
    missing = []
    if gone := agent_not_installed(choose_agent(agent, None, None)[0], agent, None):
        why, get = gone
        missing.append(f"{why}. {get[0].upper()}{get[1:]}")
    if compiler_llm(project) is None:
        missing.append("No model is configured to draft the checks. Run `contexer setup`; checks you write yourself need none.")
    return missing


def _say_what_the_gate_needs(console: Console, project: Path, secrets: list[str], refused: list[str], *, wrote: bool) -> None:
    """What the workflow file cannot do by itself. Names only: no value of a sign-in is read or shown."""
    if secrets:
        console.print(
            f"  Add each as a repository secret (Settings > Secrets and variables > Actions): [bold]{', '.join(secrets)}[/]", highlight=False
        )
        if not wrote:
            console.print("  and pass each to the job in the workflow file that runs the gate: env: NAME: ${{ secrets.NAME }}", highlight=False)
    if refused:
        term.note(
            console,
            "warn",
            f"{escape('[auth]')} uses {', '.join(refused)}, which the gate cannot be given as a repository secret; "
            f"use a name of its own there, such as CONTEXER_TEST_PASSWORD",
        )
    if wrote and _python_install(project):
        term.note(console, "warn", "The gate does not install this project's Python dependencies: add that step where the workflow file says")


def _set_up_agent(console: Console, project: Path, agent: str) -> None:
    """Register the MCP server, write the stop hook, the deny rules and the instructions for a coding agent."""
    import shutil

    from contexer.integrations.agent_setup import set_up

    names = {
        "server": ("the MCP server", "has the MCP server"),
        "hook": ("the stop hook", "runs the stop hook"),
        "permissions": ("a rule that denies the agent edits to .contexer/", "denies the agent edits to .contexer/"),
        "instructions": ("when to call Contexer", "says when to call Contexer"),
    }
    for done in set_up(project, agent):
        wrote, has = names[done.what]
        if done.path is None:  # nothing Contexer can write for this agent
            term.note(console, "warn", escape(done.note))
            continue
        where = escape(term.path(done.path))
        if done.status == "unreadable":
            term.note(console, "warn", f"{where} is not a file Contexer can read; left unchanged")
            continue
        if done.status in ("manual", "foreign"):
            why = " was not written by Contexer;" if done.status == "foreign" else ""
            term.note(console, "warn", f"{where}{why} left unchanged. {escape(done.note)}")
            continue
        if done.status == "present":
            console.print(f"{term.mark('pass')} {where} already {has}")
        else:
            console.print(f"{term.mark('pass')} Wrote {wrote} to {where}")
        if done.note:
            console.print(f"  [dim]{escape(done.note)}[/]")
    if shutil.which("contexer") is None:
        term.note(console, "warn", "`contexer` is not on your PATH; the agent starts it by that name, so install it where the agent can find it")


def _write_workflow(console: Console, path: Path, text: str) -> bool:
    """Write the workflow; False when one is there already, which is left as it is."""
    if path.exists():
        term.note(console, "warn", f"{escape(term.path(path))} already exists; left unchanged")
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    console.print(f"{term.mark('pass')} Wrote {escape(term.path(path))}")
    return True


def _when_it_saves(project: Path) -> str:
    return (
        f"when the app saves what a check types, set [app] reset in {CONFIG_FILE}: a command that puts the data back before each "
        f"check, such as {example_reset(project)}"
    )


def _write_config_template(project: Path, console: Console, more: MoreThanFiles | None) -> bool:
    """contexer.toml with an ``[app]`` table to complete. False when there is one already, which is left as it is."""
    path = project / CONFIG_FILE
    if path.exists():
        return False
    path.write_text(
        "[app]\n"
        '# How to start the app; {port} is replaced with a free port.\n'
        + "".join(f"# {line.removeprefix('# ')}\n" for line in example_start(project, more).lines)
        + 'ready_path = "/"\n'
        "ready_timeout = 120\n"
        "# When the app saves data: a command that puts the data back, run before each check.\n"
        "# Without it a check also meets what the checks before it added.\n"
        f"# {example_reset(project, more)}\n",
        encoding="utf-8",
    )
    console.print(f"{term.mark('pass')} Wrote {escape(term.path(path))}")
    return True
