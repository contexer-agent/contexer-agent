"""Non-interactive commands: verify, replay and contract management.

These are what CI and scripts call. Exit codes are part of the interface:
0 pass, 1 fail, 2 needs action, 3 error.
"""

from __future__ import annotations

import json
import os
import sys
import webbrowser
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import NamedTuple

import typer
from rich.console import Console
from rich.padding import Padding

from contexer.appserver import AppStartError, RunningApp, ServiceStartError, open_app
from contexer.appserver.services import service_log_name
from contexer.browser.tools import sign_in_secrets
from contexer.cli import term
from contexer.cli.ctrl_c import ends_at_ctrl_c
from contexer.cli.lastwords import say_why
from contexer.cli.live_server import settle_live_servers
from contexer.cli.live_site import AllowRemoteOption, refuse_unapproved_steps, say_real, unapproved_refusal
from contexer.cli.restyle_view import print_restyle, refuse_a_bad_look
from contexer.cli.term import escape
from contexer.contract import Contract, ContractError, ContractStore
from contexer.contract.coverage import hollow_checks
from contexer.contract.history import approved_in_last_commit, contracts_at
from contexer.contract.lint import FLAG_LABEL, contract_flags, contract_gaps
from contexer.contract.models import (
    INSTEAD_OF_A_RUN,
    UNCHECKED_HEADING,
    UNOBSERVABLE_HEADING,
    cannot_observe,
    numbered,
    unobservable_parts,
)
from contexer.contract.reading import CLOSED_HEADING, READING_HEADING, Narrowed
from contexer.contract.store import unread_readings
from contexer.contract.unproven import left_beside, note_approval, note_passed
from contexer.evidence import RunDir, write_evidence
from contexer.evidence.report import result_json
from contexer.gate import GateDecision, RunResult
from contexer.gate.behind_sign_in import SignInNeeded, ended_on_the_sign_in
from contexer.gate.decision import flaky_policy, goal_not_proven, running_in_ci
from contexer.gate.definition import BaseComparison, compare_with_base, contract_changes, held_for_base
from contexer.gate.grounding import Grounding, drafted_from, read_goal_pages
from contexer.gate.landing import made_from_the_sign_in
from contexer.gate.models import FlakyPolicy
from contexer.gate.redraft import redraft_once
from contexer.gate.session import SignInFailed, VerificationSession
from contexer.integrations.replay import probe as probe_access
from contexer.intent.store import IntentStore
from contexer.llm.base import LLMProvider, same_model
from contexer.llm.chat import clean_error
from contexer.verification.access import AccessReport
from contexer.verification.checks import CheckResult
from contexer.verification.left_data import at_the_end
from contexer.verification.runner import CheckRunner
from contexer.verification.verifier import Verifier
from contexer.workflow.criteria import NO_DRAFTING_MODEL, GoalAnalyzer

contract_app = typer.Typer(help="Create, review and approve acceptance contracts.", no_args_is_help=True)

_VERDICT_MARK = {"verified": "pass", "refuted": "fail", "unverified": "open"}
_METHODS = {"assertion": "[dim]proven[/]", "judgment": "[yellow]LLM-judged[/]", "heuristic": "[yellow]heuristic[/]"}
# A check that ran and did not pass is not "proven": what happened to it, in the report's words (`evidence/report.py`).
_NOT_PROVEN = {"refuted": "[red]seen to fail[/]", "unverified": "[yellow]not decided[/]"}

DirOption = typer.Option(Path("."), "--dir", "-d", help="Project directory.", file_okay=False)
UrlOption = typer.Option(None, "--url", "-u", help="Use an app you already run instead of starting one.")
SignedOutOption = typer.Option(
    False,
    "--signed-out",
    help="Draft the checks for somebody who is not signed in, though the app answers with its sign-in page and contexer.toml has no \\[auth].",
)
JudgedOption = typer.Option(
    None,
    "--judged",
    help="Criteria with no check: advisory, or block (they then stop the gate). Default: \\[gate] judged in contexer.toml, else advisory.",
)


def judged_policy(project_dir: Path, flag: str | None) -> str:
    """What a criterion with no check does to the gate: ``--judged``, else ``[gate] judged`` in contexer.toml, else advisory.

    ``verify`` and ``replay`` took the flag only, so the setting the README shows under ``[gate]`` reached
    ``run`` and never the gate. A contexer.toml that cannot be read is said by the command when it opens the app.
    """
    if flag:
        return flag
    from contexer.config.project import ProjectConfigError, load_project_config

    try:
        return load_project_config(project_dir).gate.judged
    except ProjectConfigError:
        return "advisory"


def register(app: typer.Typer, only: str | None = None) -> None:
    """Every command of ``contexer``; or ``only`` the one a coding agent started (``mcp``, ``hook``), alone.

    Importing a command imports what it needs, and ``run``, ``test`` and ``issue`` need LangChain and LangGraph.
    A process that will serve the checks or answer a stop never calls a model and is not made to load them.
    """
    if only == "hook":
        from contexer.cli.hook_cli import hook_app

        app.add_typer(hook_app, name="hook", hidden=True)
        return
    if only == "mcp":
        from contexer.cli.mcp_cli import mcp

        app.command("mcp")(mcp)
        return
    from contexer.cli.bench_cli import bench
    from contexer.cli.demo_cli import demo
    from contexer.cli.deslop_cli import deslop
    from contexer.cli.doctor_cli import doctor
    from contexer.cli.hook_cli import hook_app
    from contexer.cli.init_cli import init
    from contexer.cli.issue_cli import issue_app
    from contexer.cli.look_cli import look
    from contexer.cli.mcp_cli import mcp
    from contexer.cli.run_cli import run
    from contexer.cli.runs_cli import restore, runs_app
    from contexer.cli.setup_cli import models, setup
    from contexer.cli.test_cli import test
    from contexer.cli.update_cli import update

    # `contexer --help` lists commands by what a person is doing, in the order they meet them.
    start, build, ci, more = "Get started", "Build and prove", "CI and GitHub", "More"
    app.command("demo", rich_help_panel=start)(demo)
    app.command("setup", rich_help_panel=start)(setup)
    app.command("doctor", rich_help_panel=start)(doctor)
    app.command("init", rich_help_panel=start)(init)
    app.command("test", rich_help_panel=build)(test)
    app.command("run", rich_help_panel=build)(run)
    app.command("verify", rich_help_panel=build)(verify)
    app.command("look", rich_help_panel=build)(look)
    app.command("deslop", rich_help_panel=build)(deslop)
    app.add_typer(contract_app, name="contract", rich_help_panel=build)
    app.add_typer(runs_app, name="runs", rich_help_panel=build)
    app.command("restore", rich_help_panel=build)(restore)
    app.command("mcp", rich_help_panel=build)(mcp)
    app.add_typer(hook_app, name="hook", hidden=True)
    app.command("replay", rich_help_panel=ci)(replay)
    app.add_typer(issue_app, name="issue", rich_help_panel=ci)
    app.command("models", rich_help_panel=more)(models)
    app.command("bench", rich_help_panel=more)(bench)
    app.command("update", rich_help_panel=more)(update)


def flaky_in_gate(project_dir: Path) -> FlakyPolicy:
    """Whether a flaky check passes ``verify`` and ``replay``: ``[gate] flaky``, else it fails in CI and passes elsewhere.

    A contexer.toml that cannot be read is said by the command when it opens the app.
    """
    from contexer.config.project import ProjectConfigError, load_project_config

    try:
        setting = load_project_config(project_dir).gate.flaky
    except ProjectConfigError:
        setting = None
    return flaky_policy(setting, in_ci=running_in_ci())


# -- verify / replay -----------------------------------------------------------


def verify(
    goal: str | None = typer.Argument(None, help="Compile this goal into a draft contract and verify it."),
    contract: list[str] = typer.Option([], "--contract", "-c", help="Contract id or file to verify (repeatable)."),
    all_contracts: bool = typer.Option(False, "--all", "-a", help="Verify every contract in the project."),
    project_dir: Path = DirOption,
    url: str | None = UrlOption,
    judged: str | None = JudgedOption,
    trace: str = typer.Option("off", "--trace", help="Playwright traces: off, on-failure or on."),
    headed: bool = typer.Option(False, "--headed", help="Open the browser's window, to watch the checks being replayed."),
    json_output: bool = typer.Option(False, "--json", help="Print result.json to stdout."),
    open_report: bool = typer.Option(False, "--open", help="Open the HTML report when done."),
    github: bool = typer.Option(False, "--github", help="Post a contexer/acceptance commit status (needs GITHUB_TOKEN)."),
    probe: bool = typer.Option(
        False, "--probe", help="Also ask the app's API, signed out, for what the signed-in pages read. Advice; never changes the verdict."
    ),
    allow_remote: bool = AllowRemoteOption,
    signed_out: bool = SignedOutOption,
) -> None:
    """Prove the running app against contracts; exit 0 pass, 1 fail, 2 needs action, 3 error.

    \b
    Examples:
      contexer verify --all
      contexer verify --contract todo-basics --url http://localhost:3000
    """
    if not goal and not contract and not all_contracts:
        raise typer.BadParameter("give a GOAL, --contract ID, or --all")
    named = ContractStore(project_dir).id_of(goal) if goal else None
    if named:  # before a model is called or a file is written: it used to draft another contract (#339)
        term.error(Console(stderr=json_output), "Not started", *id_for_a_goal("verify", named, project_dir), 2)
        raise typer.Exit(code=2)
    if judged not in (None, "advisory", "block"):
        raise typer.BadParameter("--judged must be 'advisory' or 'block'")
    if trace not in ("off", "on", "on-failure"):
        raise typer.BadParameter("--trace must be 'off', 'on' or 'on-failure'")
    no_window = headed_refusal(headed)
    if no_window:
        why, remedy = no_window
        raise typer.BadParameter(f"{why}. {remedy[0].upper()}{remedy[1:]}")
    judged = judged_policy(project_dir, judged)
    console = Console(stderr=json_output)
    if goal:  # its checks are drafted here and run at once
        refuse_unapproved_steps(console, url, allow_remote)
    live = _live_servers(console, project_dir, url, ask=not json_output)
    compared = base_comparison(project_dir)
    flaky = flaky_in_gate(project_dir)
    with ends_at_ctrl_c(console, project_dir, url) as stop:
        result = stop.run(
            run_verification(
                project_dir,
                goal=goal,
                contract_refs=contract,
                all_contracts=all_contracts,
                url=url,
                judged=judged,  # type: ignore[arg-type]
                trace=trace,  # type: ignore[arg-type]
                console=console,
                probe=probe,
                headed=headed,
                compared=compared,
                flaky=flaky,
                allow_remote=allow_remote,
                signed_out=signed_out,
                live_servers=live,
            )
        )
    _report_to_github(result, console, project_dir, post=github, compared=compared)
    _finish(result, console, json_output, open_report)


def _live_servers(console: Console, project_dir: Path, url: str | None, *, ask: bool) -> list[str]:
    from contexer.cli.test_cli import is_interactive  # it imports this module

    return settle_live_servers(console, project_dir.resolve(), url, ask=ask and is_interactive())


def id_for_a_goal(command: str, contract_id: str, project_dir: Path) -> tuple[str, str]:
    """Why ``contexer <command> ID`` does not start, and the command that was meant, for the project that was named."""
    folder = f'"{project_dir}"' if " " in str(project_dir) else str(project_dir)
    where = f" --dir {folder}" if project_dir != Path(".") else ""
    return (
        f"'{contract_id}' is the id of a contract of this project, and `contexer {command}` reads what stands there as a goal",
        f"`contexer {command} --contract {contract_id}{where}` uses that contract. To draft checks for a goal, say it in a sentence.",
    )


def replay(
    project_dir: Path = DirOption,
    url: str | None = UrlOption,
    judged: str | None = JudgedOption,
    trace: str = typer.Option("on-failure", "--trace", help="Playwright traces: off, on-failure or on."),
    headed: bool = typer.Option(False, "--headed", help="Open the browser's window, to watch the checks being replayed."),
    json_output: bool = typer.Option(False, "--json", help="Print result.json to stdout."),
    open_report: bool = typer.Option(False, "--open", help="Open the HTML report when done."),
    github: bool = typer.Option(False, "--github", help="Post a contexer/acceptance commit status (needs GITHUB_TOKEN)."),
    allow_remote: bool = AllowRemoteOption,
) -> None:
    """Replay every approved contract with no LLM calls (the CI gate)."""
    verify(
        goal=None,
        contract=[],
        all_contracts=True,
        project_dir=project_dir,
        url=url,
        judged=judged,
        trace=trace,
        headed=headed,
        json_output=json_output,
        open_report=open_report,
        github=github,
        probe=False,
        allow_remote=allow_remote,
    )


def base_comparison(project_dir: Path) -> BaseComparison | None:
    """What this pull request changed in what defines done, or None when the gate is not running for one.

    Actions names a pull request's base branch in ``GITHUB_BASE_REF``, and leaves it empty for a push. The
    base is fetched when the checkout does not hold it (``contract/history.py: remote_branch``).
    """
    branch = os.environ.get("GITHUB_BASE_REF", "").strip()
    return compare_with_base(project_dir, branch) if branch else None


def changed_since_base(project_dir: Path, contracts: list[Contract], base_ref: str) -> list[str]:
    """A line for each of ``contracts`` whose content differs from the one ``base_ref`` approved, and for each deleted one.

    The contracts' part of ``gate/definition.py: compare_with_base``, for a ref this checkout already holds.
    A contract the base does not have is not listed: a new contract weakens nothing. Nothing is listed when
    ``base_ref`` cannot be read; the gate itself says that it could not compare (``BaseComparison.readable``).
    """
    project = project_dir.resolve()
    now = {c.id: c for c in contracts}
    folder = ContractStore(project).root
    before = {
        name: c
        for name, c in contracts_at(project, base_ref).items()
        if c.status == "approved" and (c.id in now or not (folder / name).exists())
    }
    return contract_changes(project, before, base_ref, now)


def _report_to_github(result: RunResult, console: Console, project_dir: Path, *, post: bool, compared: BaseComparison | None = None) -> None:
    from contexer.github import GitHubReportError, detect_target, post_status, write_step_summary

    summary = write_step_summary(result)
    if summary is not None:
        console.print(f"[dim]Job summary written to {escape(str(summary))}[/]")
    changed = list(compared.changes) if compared is not None else []
    if compared is not None and not compared.blocks:  # allowed on the base: said, and the outcome is the checks' own
        for warning in changed:
            term.note(console, "warn", escape(warning))
    if changed and summary is not None:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write("\n### What defines done changed in this pull request\n\n" + "\n".join(f"- {w}" for w in changed) + "\n")
    if not post:
        return
    try:
        target = detect_target(project_dir)
        post_status(target, result.decision)
        console.print(f"{term.mark('pass')} Posted [bold]contexer/acceptance[/] on {escape(target.repo)}@{target.sha[:8]}")
    except GitHubReportError as exc:
        term.note(console, "warn", f"GitHub status not posted: {escape(str(exc))}")


def headed_refusal(headed: bool, *, platform: str = sys.platform, env: Mapping[str, str] | None = None) -> tuple[str, str] | None:
    """Why ``--headed`` cannot be followed here and what to do, or None when it can (or was not asked for).

    A browser with a window needs a desktop. Windows and macOS have one; Linux has one when a display is
    named, which a CI runner or an SSH session has not. Said before anything starts: the browser would
    otherwise fail to launch after the coding agent's first turn was paid for.
    """
    env = os.environ if env is None else env
    if not headed or not platform.startswith("linux") or env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
        return None
    return (
        "--headed opens a browser window, and this machine has no display (DISPLAY is not set)",
        "run without --headed: the checks replay the same way, and the report has a screenshot of each one.",
    )


async def run_verification(
    project_dir: Path,
    *,
    goal: str | None = None,
    contract_refs: list[str] | None = None,
    all_contracts: bool = False,
    url: str | None = None,
    judged: str = "advisory",
    trace: str = "off",
    console: Console | None = None,
    llm: LLMProvider | None = None,
    probe: bool = False,
    headed: bool = False,
    compared: BaseComparison | None = None,
    flaky: FlakyPolicy = "pass",
    allow_remote: bool = False,
    signed_out: bool = False,
    live_servers: Sequence[str] = (),
) -> RunResult:
    """Resolve contracts, start the app, verify, and write the evidence. ``headed``: the browser has a window.

    ``compared``: what a pull request changed in what defines done; the decision is never a pass while it holds.
    ``flaky``: whether a check that passed only on its second replay passes (``gate/decision.py: flaky_policy``).
    ``signed_out``: a goal's checks are drafted though the app answers with its sign-in page and there is no ``[auth]``.
    ``allow_remote``: contracts that are not approved as they are now may act on a live ``url`` (``cli/live_site.py``).
    ``live_servers``: what the report says of the servers outside this computer the app uses (``cli/live_server.py``).
    """
    access: AccessReport | None = None
    not_started: AppStartError | None = None
    console = console or Console()
    project = project_dir.resolve()
    store = ContractStore(project)
    contracts = _resolve_contracts(store, contract_refs or [], all_contracts)

    run = RunDir.create(project)
    runner = CheckRunner(trace=trace, headless=not headed)  # type: ignore[arg-type]
    session = VerificationSession(project, run, verifier=Verifier(llm_provider=None, runner=runner))
    _print_start(console, project, goal, contracts)

    def status(message: str) -> None:
        console.print(f"  [dim]{escape(message)}[/]")

    refused = None if goal else unapproved_refusal(url, allow_remote, contracts)
    if refused:  # a result like any other: the job summary, the commit status and --json say it, and nothing was opened
        result = session.result(None, [], GateDecision(outcome="needs_action", reasons=[refused]), require_approval=True)
        result.decision = held_for_base(result.decision, compared)
        write_evidence(result, run)
        render_result(console, result)
        return result
    if not goal:
        say_real(console, url)

    try:
        undefined = session.undefined_data(contracts)
        if undefined is not None:  # known from the contracts and contexer.toml: said before the app is started
            raise AppStartError(undefined)
        with open_app(project, url, log_path=run.server_log, on_status=status) as app:
            term.fields(console, [("App", f"{escape(app.shown_url)} [dim]({app.kind})[/]")])
            with console.status("[dim]Loading the app...[/dim]"):
                if goal:
                    await session.put_data_back(app)  # checks are drafted from the page
                await session.observe(app, patient=bool(goal))
            not_tested: str | None = None
            cannot_sign_in = bool(goal) and session.sign_in_error is not None  # nothing is drafted from the signed-out site (#337)
            grounding = Grounding()
            if goal and not cannot_sign_in:
                with console.status("[dim]Reading the pages the goal is about...[/dim]"):
                    grounding = await read_goal_pages(session, app, goal)  # the first page, and the pages the goal names
            behind = grounding.sign_in if not signed_out else None
            if goal and not cannot_sign_in and behind is None:
                analyzer = GoalAnalyzer(llm_provider=llm or compiler_llm(project))
                with console.status("[dim]Compiling the goal into executable checks...[/dim]"):
                    drafted = await session.compile(goal, analyzer, store.unique_id(goal), app.repo_context, ui_snapshot=grounding.ui_snapshot)
                not_tested = goal_not_tested(drafted, analyzer.last_error, judged) or (grounding.warning if grounding.held else None)
                print_drafted_from(console, grounding.pages, grounding.warning)
                print_drafted_by(console, analyzer)
                if not drafted.nothing_tests_the_goal():  # such a draft is not written, as `contract draft` writes none
                    path = store.save(drafted)
                    term.fields(console, [("Draft", escape(term.path(path)))])
                    warn_if_weak_draft(console, drafted, analyzer.last_error)
                    contracts = [drafted, *(c for c in contracts if c.id != drafted.id)]  # not the draft it replaced
            if behind is not None:
                say_auth_example(console, SignInNeeded(behind))
                decision = GateDecision(outcome="error", reasons=[f"{behind.why}. No check was drafted and no model was called.", behind.advice])
                result = session.result(app, [], decision, require_approval=False)
            elif cannot_sign_in:
                nothing = f"No check was drafted and no model was called. {sign_in_remedy(session.sign_in_advice, session.sign_in_screenshot)}"
                decision = GateDecision(outcome="error", reasons=[session.sign_in_failure(app), nothing])
                result = session.result(app, [], decision, require_approval=False)
                result.sign_in_failed = session.sign_in_error or ""
            elif not_tested and not contracts:
                result = session.result(app, [], GateDecision(outcome="needs_action", reasons=[not_tested]), require_approval=False)
            else:
                with console.status(f"[dim]Running {sum(len(c.criteria) for c in contracts)} checks in Chromium...[/dim]"):
                    result = await session.verify(
                        app,
                        contracts,
                        require_approval=not goal,
                        judged_policy=judged,  # type: ignore[arg-type]
                        flaky_policy=flaky,
                    )
                if not_tested:  # the page loading clean is not this goal proven: never a pass, in the text and in --json
                    result.decision = goal_not_proven(result.decision, not_tested)
            if probe:
                with console.status("[dim]Asking the app's API as a signed-out visitor...[/dim]"):
                    access = await probe_access(session, app, contracts)
    except AppStartError as exc:
        not_started = exc
        decision = GateDecision(outcome="error", reasons=[str(exc)])
        result = session.result(None, [], decision, require_approval=not goal, error=str(exc))
        result.server_log_tail = exc.log_tail

    unrecorded = note_passed(project, result.all_passed())  # a later run holds what passed here as earlier behaviour (#319)
    result.decision = held_for_base(result.decision, compared)  # before the evidence: it says what the exit code says
    result.decision.caveats += live_servers
    if unrecorded:  # true of the result without deciding it
        result.decision.caveats.append(unrecorded)
    unread = unread_readings(contracts) if result.decision.outcome == "pass" else ""
    if unread:  # nor does this: the checks passed, for a reading of the goal no person approved (#371)
        result.decision.caveats.insert(0, unread)  # first: a list of caveats is cut at its end
    write_evidence(result, run)
    render_result(console, result, not_started)
    if access is not None:
        (run.path / "access.json").write_text(json.dumps(access.as_dict(), indent=2), encoding="utf-8")
        _render_access(console, access)
    return result


def _render_access(console: Console, access: AccessReport) -> None:
    term.section(console, "Access", "advice from asking the app's API signed out; it does not change the verdict")
    for finding in access.findings:
        console.print(f"  {term.mark('open')} {escape(finding.line())}")
    console.print(f"  [dim]{escape(access.summary())}[/]")
    if access.findings:
        console.print("  [dim]If that data is not meant for everyone, the server must check who is asking.[/]")


def _resolve_contracts(store: ContractStore, refs: list[str], all_contracts: bool) -> list[Contract]:
    """The contracts to verify. One that cannot be read ends the command (``cli/__init__.py`` says why, exit 3).

    It used to be raised as a bad parameter: a usage box and exit 2, which a gate reads as "needs action",
    for a file that was cut off.
    """
    contracts = [store.load(ref) for ref in refs]
    if all_contracts:
        known = {c.id for c in contracts}
        contracts.extend(c for c in store.list() if c.id not in known)
    return contracts


def sign_in_remedy(advice: str, screenshot: Path | None) -> str:
    """What to do about a sign-in that failed before a draft, with the place of the picture of it."""
    return advice + (f" What the browser showed: {term.path(screenshot)}" if screenshot is not None else "")


def say_auth_example(console: Console, failed: SignInFailed) -> None:
    """The ``[auth]`` section that is missing, to copy: no line of it is broken for a narrow terminal."""
    if isinstance(failed, SignInNeeded) and failed.example:
        out = Console(stderr=True) if console.quiet else console
        out.print(f"[dim]For contexer.toml:[/]\n\n{escape(failed.example)}\n", highlight=False, soft_wrap=True)


def why_not_tried(contract: Contract) -> str:
    """The rule by which ``preview_draft`` runs nothing of ``contract``; '' when it tries it."""
    if not any(c.check for c in contract.criteria):
        return "none of them runs in a browser"
    if contract.origin.strip():
        return f"the goal came from {contract.origin.strip()}, and such checks run only once they are approved"
    return ""


async def preview_draft(session: VerificationSession, app: RunningApp, contract: Contract) -> RunResult | None:
    """Run a draft's checks once on the app as it is now, so its reviewer sees how they fare.

    None when a rule says it is not run (``why_not_tried``). A trial that broke is an error with its reason.
    """
    if not any(c.check for c in contract.criteria):
        return None
    if contract.origin.strip():
        # Drafted from text anyone could write (an issue). Its steps are not run until a person has approved them.
        return None
    try:
        return await session.verify(app, [contract], require_approval=False)
    except Exception as exc:  # a preview must never cost the user their draft
        why = f"{type(exc).__name__}: {clean_error(exc, session.verifier.runner.masker(app.url))}"  # masked, then cut
        return session.result(app, [], GateDecision(outcome="error", reasons=[why]), require_approval=False)


def from_origin(contract: Contract, origin: str) -> Contract:
    """``contract`` saying where its goal came from, when that is not a person at this terminal; else as it is."""
    if not origin.strip() or contract.origin.strip():
        return contract
    return contract.model_copy(update={"origin": origin})


def draft_steps(analyzer: GoalAnalyzer, session: VerificationSession) -> tuple[str, str, str]:
    """What drafting on the app is doing, in the order it is done, for ``term.working``."""
    first = "Signing in, then reading the first page" if session.auth is not None else "Reading the first page"
    asks = "Asking the model for the checks, which can take some minutes" if analyzer.llm_provider is not None else "Drafting the checks without a model"
    return first, "Reading the pages the goal is about", asks


async def try_draft(
    session: VerificationSession,
    app: RunningApp,
    analyzer: GoalAnalyzer,
    drafted: Contract,
    ui_snapshot: str,
    origin: str = "",
    on_step: Callable[[str], None] = lambda _step: None,
) -> tuple[Contract, RunResult | None]:
    """A draft tried on the app as it is, and drafted once more when its steps name what the page does not have (#287).

    The draft that is kept and its replay; which one is kept is decided in ``gate/redraft.py``, by code. What
    a person is told about it is left on ``analyzer.redraft_line`` for ``print_draft_preview``.

    A draft with an ``origin`` came from text anyone could write (an issue), and its steps are what a model
    made of that text: it is marked with the origin here, before anything can replay it, so neither replay
    below runs. The contract a drafting model returns does not say where its goal came from.
    """
    drafted = from_origin(drafted, origin)
    if not why_not_tried(drafted):
        count = len(drafted.criteria)
        on_step(f"Trying {count} {'check' if count == 1 else 'checks'} on the app as it is")
    preview = await preview_draft(session, app, drafted)
    if ended_on_the_sign_in(_tried_results(preview), drafted.goal) is not None:
        return drafted, preview  # another draft would end there too (#407)

    async def trial(again: Contract) -> RunResult | None:
        on_step("Trying the new draft on the app")
        return await preview_draft(session, app, again)

    def asking() -> None:
        on_step("Asking the model once more, about what did not fit the app or the goal")

    tried = await redraft_once(
        analyzer, drafted, preview, trial, ui_snapshot=ui_snapshot, secrets=sign_in_secrets(session.auth), origin=origin, on_ask=asking
    )
    analyzer.redraft_line = tried.line
    return tried.contract, tried.preview


def _tried_results(preview: RunResult | None) -> list[CheckResult]:
    """What each check of a draft did when it was tried; one that did not run is left out."""
    outcomes = preview.contracts if preview is not None else []
    return [r.check_result for o in outcomes if o.verification for r in o.verification.criteria_results if r.check_result is not None]


class DraftedOnTheApp(NamedTuple):
    """A draft as ``contexer contract draft`` ends with it, before it is saved or shown."""

    contract: Contract
    # The draft tried on the app as it is. An error with its reason when the app did not start or the trial broke.
    preview: RunResult | None
    grounding: Grounding
    start_error: str = ""  # why the app did not start: the draft was then made without the live UI, and not tried


async def draft_on_the_app(
    project_dir: Path,
    goal: str,
    analyzer: GoalAnalyzer,
    contract_id: str,
    url: str | None = None,
    *,
    on_start_error: Callable[[AppStartError], None] | None = None,
    signed_out: bool = False,
    on_step: Callable[[str], None] = lambda _step: None,
) -> DraftedOnTheApp:
    """Draft a goal's checks on the running app and try them there: all of ``contract draft`` but the saving and the printing.

    The draft suite of ``contexer bench`` calls it too, so what it measures is what the command does (#352).
    ``on_start_error`` is told when the app does not start, before the model is asked. Raises ``SignInFailed``,
    also before it, where the signed-out site would be read instead (#337), and ``SignInNeeded`` where the goal is about
    a page behind a sign-in and there is no ``[auth]`` (#407), unless ``signed_out`` says that this is meant.
    ``on_step`` is told what is done next (``term.working``).
    """
    grounding = Grounding()
    session = VerificationSession(project_dir, RunDir.create(project_dir))
    first, pages, asks = draft_steps(analyzer, session)
    try:
        with open_app(project_dir, url, on_status=on_step) as app:
            on_step(first)
            await session.observe_to_draft(app)
            on_step(pages)
            grounding = await read_goal_pages(session, app, goal)  # and the pages the goal names
            if grounding.sign_in is not None and not signed_out:
                raise SignInNeeded(grounding.sign_in)
            on_step(asks)
            drafted = await session.compile(goal, analyzer, contract_id, app.repo_context, ui_snapshot=grounding.ui_snapshot)
            contract, preview = await try_draft(session, app, analyzer, drafted, grounding.ui_snapshot, on_step=on_step)
            return DraftedOnTheApp(contract, preview, grounding)
    except AppStartError as exc:
        if on_start_error is not None:
            on_start_error(exc)
        on_step(asks)
        not_started = GateDecision(outcome="error", reasons=["the app did not start"])  # why is in ``start_error``
        preview = session.result(None, [], not_started, require_approval=False)
        return DraftedOnTheApp(await session.compile(goal, analyzer, contract_id), preview, grounding, str(exc))


def print_draft_preview(console: Console, result: RunResult | None, redrafted: str = "", not_tried: str = "") -> None:
    """Facts for the person approving a draft: which checks already pass, fail, or cannot run yet, or that none was tried.

    ``redrafted``: the one line that says the draft was drafted once more after its replay, and which was kept.
    ``not_tried``: why there is no ``result`` (``why_not_tried``); '' for a contract that was not drafted just now.
    """
    if result is not None and result.decision.outcome == "error":
        not_tried = " ".join(result.decision.reasons) or "the trial ended in an error"
    if result is None or result.decision.outcome == "error":
        if not_tried:  # said: the checklist above reads as if its checks had been run (#337)
            console.print()
            term.note(console, "warn", f"The checks were not tried on the app as it is now: {escape(not_tried)}")
        return
    executed = [
        r
        for o in result.contracts
        for r in (o.verification.criteria_results if o.verification else [])
        if r.check_result is not None
    ]
    if not executed:
        return
    passing = [r for r in executed if r.verdict == "verified"]
    failing = [r for r in executed if r.verdict == "refuted"]
    # What the app stopped (its rate limit, or a session it ended) says nothing about the check's own words (#290).
    stopped = [r for r in executed if r.verdict == "unverified" and r.limited]
    blocked = [r for r in executed if r.verdict == "unverified" and not r.limited]
    term.section(console, "Tried on the app as it is now", "before any change")
    if redrafted:  # said first: the counts below are of the draft that was kept
        console.print(f"  {term.mark('info')} {escape(redrafted)}", highlight=False)
    if passing:
        console.print(
            f"  {term.mark('pass')} {len(passing)} already pass [dim]· they will guard that behaviour from now on: "
            f"{escape(', '.join(r.criterion_id for r in passing))}[/]"
        )
        for r in passing:
            if r.check_result is not None and r.check_result.limit_line():  # it passed on a replay the app allowed
                console.print(f"      [dim]{escape(r.criterion_id)}: {escape(r.check_result.limit_line())}[/]", highlight=False)
    if failing:
        console.print(f"  {term.mark('fail')} {len(failing)} fail [dim]· the change must make them pass, or the check is wrong[/]")
        for r in failing:
            detail = r.check_result.summary() if r.check_result else r.evidence
            console.print(f"      [dim]{escape(r.criterion_id)}: {escape(detail[:160])}[/]")
            if r.check_result is not None and r.check_result.near:  # what the page has instead of the target (#257)
                console.print(f"        [dim]{escape(r.check_result.near)}[/]")
            if r.check_result is not None and r.check_result.once_line():  # its second replay was stopped (#295)
                console.print(f"        [dim]{escape(r.check_result.once_line())}[/]", highlight=False)
            if r.check_result is not None and r.check_result.other_line():  # its two replays failed differently (#353)
                console.print(f"        [dim]{escape(r.check_result.other_line())}[/]", highlight=False)
    if blocked:
        console.print(
            f"  {term.mark('open')} {len(blocked)} could not run [dim]· the element is not there yet, "
            "or the check names it differently[/]"
        )
        for r in blocked:
            step = r.check_result.failed_step if r.check_result and r.check_result.failed_step else r.evidence
            console.print(f"      [dim]{escape(r.criterion_id)}: {escape(step[:160])}[/]")
            if r.check_result is not None and r.check_result.near:  # what the page has instead of the target (#257)
                console.print(f"        [dim]{escape(r.check_result.near)}[/]")
            if r.check_result is not None and r.check_result.once_line():  # its second replay was stopped (#295)
                console.print(f"        [dim]{escape(r.check_result.once_line())}[/]", highlight=False)
            if r.check_result is not None and r.check_result.other_line():  # its two replays failed differently (#353)
                console.print(f"        [dim]{escape(r.check_result.other_line())}[/]", highlight=False)
    if stopped:
        console.print(
            f"  {term.mark('open')} {len(stopped)} could not be checked [dim]· the app stopped the replay; "
            "this says nothing about the check or the app's behaviour[/]"
        )
        for r in stopped:
            why = r.check_result.limit_line() if r.check_result is not None else r.evidence
            console.print(f"      [dim]{escape(r.criterion_id)}: {escape(why)}[/]", highlight=False)
    if passing and not failing and not blocked and not stopped:
        console.print(
            f"  {term.mark('warn')} Every check already passes. [dim]If the goal asks for new behaviour, "
            "these checks do not test it yet.[/]"
        )


def print_drafted_from(console: Console, pages: Sequence[str], warning: str = "") -> None:
    """Above the checks: the pages of the app the draft was grounded on, or that it saw none.

    ``warning``: a page the goal names was answered with another one (``Grounding.warning``).
    """
    if pages:
        console.print(f"[dim]{escape(drafted_from(pages))}[/]", highlight=False)
    else:
        term.note(console, "warn", escape(drafted_from(pages)))
    if warning:
        term.note(console, "warn", escape(warning))


def print_drafted_by(console: Console, analyzer: GoalAnalyzer) -> None:
    """Which model wrote the checks, and say so when it is not the one that was asked."""
    asked = analyzer.llm_provider.model if analyzer.llm_provider else None
    served = analyzer.drafted_by
    if not served:
        return
    if asked and not same_model(asked, served):
        term.note(
            console,
            "warn",
            f"Drafted by {escape(served)} [dim]({escape(asked)} was unavailable, so the provider fell back; "
            "review these checks with extra care or retry later)[/]",
        )
    else:
        console.print(f"[dim]Drafted by {escape(served)}[/]")


def _rate_limited(reason: str | None) -> bool:
    return bool(reason) and ("rate limit" in str(reason).lower() or "429" in str(reason) or "free-models-per-day" in str(reason))


def goal_not_tested(contract: Contract, why: str | None, judged: str = "advisory") -> str | None:
    """Why a pass of ``contract``, just drafted from a goal, would say nothing about the goal. None when its checks test it.

    Two rules meet here, and each ends with the next command. No model drafted the checks that run (``source`` is
    ``rules``; ``why`` is the analyzer's ``last_error``): the one check that gates is that the page loads,
    whatever the goal. Or a model did and nothing in the app shows what the goal asks
    (``Contract.nothing_tests_the_goal``): what is left is the same page load.
    """
    if contract.nothing_tests_the_goal():
        return cannot_observe(contract.unobservable_lines(), "No contract was saved.")
    if contract.source != "rules":
        # A model wrote no check that can run for a part of the goal, and what gates is the same page load (#538).
        fits = contract.why_it_fits_every_goal(judged)
        again = "Next: run this again, or choose a stronger model with `contexer setup`."
        return f"[{contract.id}] {fits}, which does not prove the goal. {again}" if fits else None
    if why == NO_DRAFTING_MODEL:
        because, then = f": {why}", "`contexer setup` to choose a model, then run this again"
    elif _rate_limited(why):
        because, then = f" ({str(why).rstrip('.')})", "run this again when the model's limit has reset"
    elif why:
        because, then = f" ({why.rstrip('.')})", "`contexer doctor` to see whether the model answers, then run this again"
    else:
        because, then = ": the model returned none that can be run", "run this again, or choose a stronger model with `contexer setup`"
    return (
        f"[{contract.id}] no model drafted checks for this goal{because}. What ran came from fixed rules and "
        f"does not prove the goal. Next: {then}."
    )


def refuse_what_tests_no_goal(console: Console, contract: Contract, store: ContractStore) -> None:
    """Before an approval: end the command when no check of ``contract`` tests its goal, else say so where only a person can tell.

    Fixed rules write one check that runs, a page load, for whatever goal: approved, it was a PASS for a feature that does not
    exist (#538). A model or a person that wrote no more than that may have meant it.
    """
    from contexer.cli.test_cli import CHECKS_BY_HAND

    path, why, then = store.path_for(contract.id), "", ""
    if contract.unobservable and contract.nothing_tests_the_goal():
        why, then = unobservable_parts(contract.unobservable_lines()), INSTEAD_OF_A_RUN
    elif contract.nothing_tests_the_goal():  # nobody said that the app cannot show it: the check may only be too weak
        found = hollow_checks([(c.description, c.check) for c in contract.criteria])
        why = f"no check shows what it says it does: {numbered(contract.unobservable_lines())}. Why: {'; '.join(dict.fromkeys(found.values()))}"
        then = (
            f"in {path}, have it expect what the page shows when that is true ({CHECKS_BY_HAND}). "
            "What nothing in the app shows is work to do without Contexer."
        )
    elif fits := contract.why_it_fits_every_goal(judged_policy(store.project_dir, None)):
        why, then = fits, a_check_for_the_goal(path)
    if why:
        if contract.status == "approved":  # by an earlier version: `contexer contract list` goes on showing it as approved (#571)
            stands = "Its earlier approval stands: `contexer verify` goes on running it, and its pass says nothing about the goal"
            why = f"{why.rstrip('.')}. {stands}"
        term.error(console, "Not approved", why, then, 2)
        raise typer.Exit(code=2)
    if little := contract.what_little_it_shows():
        term.note(console, "warn", escape(little))


def a_check_for_the_goal(path: Path) -> str:
    """What a person can do about a contract at ``path`` that would be the same for whatever goal."""
    from contexer.cli.test_cli import CHECKS_BY_HAND

    return f"add a check for the goal to {path} ({CHECKS_BY_HAND}), or draft it again with a stronger model (`contexer setup` chooses one)."


def warn_if_weak_draft(console: Console, contract: Contract, reason: str | None = None, project_dir: Path | None = None) -> None:
    """Say loudly when a draft did not come from the model, and why, before anyone approves it."""
    if contract.source != "rules":
        return
    executable = sum(1 for c in contract.criteria if c.check)
    if reason is None and project_dir is not None and compiler_llm(project_dir) is None:  # an earlier draft, and no model is there (#571)
        reason = NO_DRAFTING_MODEL
    why = f"Why: {reason}\n" if reason else ""
    hint = "Retry"
    if reason and "free-models-per-day" in reason:
        hint = "OpenRouter's daily free-model limit is used up (it resets at 00:00 UTC; credits raise it). Retry later"
    elif reason and ("rate limit" in reason.lower() or "429" in reason):
        hint = "The model is rate-limited. Retry in a minute"
    console.print()
    term.note(console, "warn", "[bold yellow]Weak draft[/]")
    if reason == NO_DRAFTING_MODEL:  # there was no model to return anything, and a stronger one is not what is missing
        console.print(
            f"  No model is configured, so this draft was built from simple rules and only has {executable} "
            "executable check(s): far too few to define done."
        )
        console.print(
            "  Run `contexer setup` to choose a model (or set ANTHROPIC_API_KEY, OPENAI_API_KEY or OPENROUTER_API_KEY), "
            "or edit the contract file and add checks before approving it."
        )
        return
    console.print(
        "  The model did not return usable checks, so this draft was built from simple rules and only "
        f"has {executable} executable check(s): far too few to define done."
    )
    if why:
        console.print(f"  [dim]{escape(why.strip())}[/]")
    console.print(
        f"  {escape(hint)}, use a stronger drafting model (ANTHROPIC_API_KEY or OPENAI_API_KEY, or \\[compiler] in "
        "contexer.toml), or edit the contract file and add checks before approving it."
    )


def compiler_llm(project_dir: Path | None = None) -> LLMProvider | None:
    """The model that compiles goals into checks: [compiler] in contexer.toml, then env, then any key."""
    from contexer.config.project import ProjectConfigError, load_project_config, load_project_env
    from contexer.config.settings import load_config
    from contexer.llm.factory import compiler_provider

    settings = None
    if project_dir is not None:
        load_project_env(project_dir)  # a model key kept in the project's .env
        try:
            settings = load_project_config(project_dir).compiler
        except ProjectConfigError:
            settings = None
    try:
        return compiler_provider(load_config(), settings)
    except Exception:
        return None



def _finish(result: RunResult, console: Console, json_output: bool, open_report: bool) -> None:
    if json_output:
        sys.stdout.write(result_json(result) + "\n")
    if open_report and result.run_dir:
        webbrowser.open(Path(result.run_dir, "report.html").resolve().as_uri())
    raise typer.Exit(code=result.decision.exit_code)


# -- rendering -----------------------------------------------------------------


def _print_start(console: Console, project: Path, goal: str | None, contracts: list[Contract]) -> None:
    term.header(console, "verify", project.name)
    rows = [("Goal", escape(goal))] if goal else []
    rows += [("Contract", f"{escape(c.id)} [dim]· {c.status}[/]") for c in contracts]
    term.fields(console, rows)


_CONTRACT_STATUS = {"approved": "[dim]approved[/]", "draft": "[yellow]draft[/]", "modified": "[yellow]modified since approval[/]"}


def start_log(exc: AppStartError, run_dir: str | Path) -> Path | None:
    """The file of the run folder that holds what the app, or the service, printed that did not start; None when there is none."""
    file = Path(run_dir) / (service_log_name(exc.service) if isinstance(exc, ServiceStartError) and exc.service else "server.log")
    return file if file.is_file() else None


def say_no_app(console: Console, project: Path, exc: AppStartError) -> None:
    """Before a draft is made without the app: why it did not start, and the end of what it printed."""
    term.note(console, "warn", escape(str(exc)))
    say_why(console, project, exc.printed, exc.advice, indent=2)
    console.print("  [dim]Drafting without the live UI.[/]")


def render_result(console: Console, result: RunResult, not_started: AppStartError | None = None) -> None:
    for outcome in result.contracts:
        contract = outcome.contract
        term.section(console, contract.goal)
        console.print(f"[dim]{escape(contract.id)} ·[/] {_CONTRACT_STATUS[contract.status]}")
        verification = outcome.verification
        if verification is None:
            continue
        for r in verification.criteria_results:
            check = r.check_result
            if check is not None and r.passed and check.flaky:
                # It counts as passed, and it failed once on this code: a mark of its own and what it saw then.
                console.print(f"  {term.mark('warn')} {escape(r.description)} [dim]· {escape(r.criterion_id)} ·[/] [yellow]flaky[/]")
                console.print(f"      [yellow]{escape(check.flaky_line())}[/]")
                continue
            method = _NOT_PROVEN[r.verdict] if r.method == "assertion" and r.verdict in _NOT_PROVEN else _METHODS.get(r.method, r.method)
            console.print(f"  {term.mark(_VERDICT_MARK[r.verdict])} {escape(r.description)} [dim]· {escape(r.criterion_id)} ·[/] {method}")
            if check is not None and not r.passed:
                for line in check.failure_report().splitlines()[1:10]:
                    style = "red" if line.strip().startswith(("actual", "uncaught", "console error")) else "dim"
                    console.print(f"      [{style}]{escape(line.strip())}[/]")
                if check.left_data:  # what may be in the app's data; the end says what to do about it (#537)
                    console.print(Padding(f"[yellow]{escape(check.left_data)}[/]", (0, 0, 0, 6), expand=False))
            elif check is None and not r.passed and r.evidence:
                console.print(f"      [dim]{escape(r.evidence)}[/]")
    render_decision(console, result, not_started)


def render_decision(console: Console, result: RunResult, not_started: AppStartError | None = None) -> None:
    """The verdict line, its reasons, and where the evidence is. ``not_started``: why nothing ran, with what the app printed."""
    d = result.decision
    console.print()
    console.print(f"[bold {term.OUTCOME_STYLE[d.outcome]}]{escape(d.headline())}[/]")
    term.bullets(console, [escape(reason) for reason in d.reasons[:6]])
    if len(d.reasons) > 6:
        console.print(f"  [dim]… {len(d.reasons) - 6} more in the report[/]")
    if not_started is not None:
        say_why(console, Path(result.project_dir), not_started.printed, not_started.advice, start_log(not_started, result.run_dir))
    term.bullets(console, [escape(caveat) for caveat in d.caveats[:6]])  # flaky passes: true of it, not why
    if len(d.caveats) > 6:
        console.print(f"  [dim]… {len(d.caveats) - 6} more in the report[/]")
    rows: list[tuple[str, str]] = []
    # Checks from fixed rules are not offered for approval as they are: the reason above says what to do first.
    drafts = [o.contract.id for o in result.contracts if o.contract.status != "approved" and o.contract.source != "rules"]
    if drafts and not result.require_approval:
        rows.append(("Approve", f"contexer contract approve {escape(drafts[0])}"))
    if result.browser is not None:  # what replayed the checks, as it said of itself: not a fixed word
        rows.append(("Browser", escape(result.browser.describe())))
    rows += data_rows(len(result.may_have_saved), result, " ".join([*d.reasons[:6], *d.caveats[:6]]))
    if result.run_dir:
        rows.append(("Report", escape(term.path(Path(result.run_dir, "report.html")))))
    rows.append(("Took", term.duration(result.duration_seconds)))
    console.print()
    term.fields(console, rows, indent=0)


def data_rows(saved: int, shown: RunResult | None, said: str) -> list[tuple[str, str]]:
    """The row at the end of a command of which ``saved`` checks may have saved something, and what to do about it (#537).

    In CI, where the data goes with the job, only when a failed check of ``shown`` says that it may have met such data. ``said``:
    what else the command prints at its end; none where that names the reset already.
    """
    for_nobody = running_in_ci() and not (shown is not None and shown.says_what_was_left())
    return [] if not saved or for_nobody or "[app] reset" in said else [("Data", escape(at_the_end(saved)))]


def print_readings(console: Console, readings: Sequence[Narrowed]) -> None:
    """Under the checks: for which reading of the goal they are. A person who approves them settles it (#371)."""
    taken = [line for reading in readings if not reading.settled for line in reading.covers()]
    closed = [reading.closed_line() for reading in readings if reading.settled]
    for heading, lines in ((READING_HEADING, taken), (CLOSED_HEADING, closed)):
        if lines:
            console.print()
            console.print(f"  [yellow]{heading}[/]")
            term.bullets(console, [escape(line) for line in lines], indent=4)


def print_unused(console: Console, lines: Sequence[str]) -> None:
    """Under the checks: a field of a form on the page that no check changes. A note, and calm: the goal may not mean it (#409)."""
    if lines:
        console.print()
        console.print("  [dim]On the page, and in no check:[/]")
        term.bullets(console, [escape(line) for line in lines], indent=4)


def print_checklist(console: Console, contract: Contract, *, steps: bool = True, seen: str | None = None) -> None:
    """A contract as a numbered checklist, each check's steps beneath it.

    ``seen``: the text of the pages the contract was just drafted from, for the flags (``contract/lint.py``).
    """
    if contract.restyle is not None:  # approved with the checks, so read wherever they are
        print_restyle(console, contract.restyle)
    executable = sum(1 for c in contract.criteria if c.check)
    term.section(console, "Definition of done", f"{contract.id} · {executable} of {len(contract.criteria)} checks run in a browser")
    flags = contract_flags(contract, seen)
    for n, criterion in enumerate(contract.criteria, 1):
        how = "" if criterion.check else " [yellow](judged by a model)[/]"
        console.print(f"  [dim]{n:>2}[/]  {escape(criterion.description)}{how}")
        if steps and criterion.check:
            for line in criterion.check.describe_lines():
                console.print(f"      [dim]{escape(line)}[/]")
            for flag in flags.get(criterion.id, []):  # code read the check: it may pass whatever the code does
                console.print(f"      [yellow]{FLAG_LABEL}{escape(flag)}[/]", highlight=False)
    if steps:  # what the checks leave out together (contract/gaps.py): about none of them alone, so after the last
        for gap in contract_gaps(contract, seen):
            console.print(f"      [yellow]{FLAG_LABEL}{escape(gap)}[/]", highlight=False)
    print_readings(console, contract.narrowed)
    print_unused(console, contract.unused_lines())
    left_out = contract.unchecked_lines()
    if left_out:  # wherever the checks are read, what they leave out of the goal is read with them
        console.print()
        console.print(f"  [yellow]{UNCHECKED_HEADING}[/]")
        term.bullets(console, [escape(line) for line in left_out], indent=4)
    not_checked = contract.unobservable_lines()
    if not_checked:  # apart from the checks: nothing above proves these
        console.print()
        console.print(f"  [yellow]{UNOBSERVABLE_HEADING}[/]")
        term.bullets(console, [escape(line) for line in not_checked], indent=4)


# -- contract subcommands --------------------------------------------------------


@contract_app.command("list")
def contract_list(project_dir: Path = DirOption) -> None:
    """List the project's contracts and their approval status."""
    console = Console()
    # The ones that can be read are still listed: this is the command a person runs to see what is wrong.
    contracts, unreadable = ContractStore(project_dir).readable()
    if not contracts and not unreadable:
        console.print("[dim]No contracts yet. Create one with:[/] contexer contract draft \"<goal>\"")
        return
    colors = {"approved": "dim", "draft": "yellow", "modified": "red"}
    for c in contracts:
        checks = sum(1 for crit in c.criteria if crit.check)
        console.print(
            f"[{colors[c.status]}]{c.status:<9}[/] [bold]{escape(c.id)}[/] "
            f"[dim]{checks}/{len(c.criteria)} executable ·[/] {escape(c.goal.splitlines()[0] if c.goal else '')}"
        )
    for problem in unreadable:
        term.note(Console(stderr=True), "fail", escape(str(problem)))
    if unreadable:
        raise typer.Exit(code=3)


@contract_app.command("show")
def contract_show(contract_id: str, project_dir: Path = DirOption) -> None:
    """Print a contract as a readable checklist."""
    console = Console()
    contract = _load_or_exit(ContractStore(project_dir), contract_id)
    console.print()
    console.print(f"[bold]{escape(contract.goal)}[/]")
    rows = [("Status", f"{contract.status} [dim]· drafted from {contract.source}[/]")]
    if contract.approval:
        a = contract.approval
        rows.append(("Approved", f"by {escape(a.by)} at {escape(a.at)} [dim]· sha256 {a.sha256[:12]}[/]"))
    term.fields(console, rows, indent=0)
    print_checklist(console, contract)


@contract_app.command("remove")
def contract_remove(
    contract_id: str,
    project_dir: Path = DirOption,
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask before removing a contract that was approved."),
) -> None:
    """Remove a contract. A draft is removed at once; a contract that was approved is asked about first."""
    from contexer.cli.test_cli import is_interactive

    console = Console()
    store = ContractStore(project_dir)
    try:
        path = store.contract_file(contract_id)  # an id of this project; never a path
    except ContractError as exc:
        Console(stderr=True).print(f"[red]✗[/] {escape(str(exc))}")
        raise typer.Exit(code=3) from exc
    try:
        contract = store.load(contract_id)
        # What is lost with it, said before the question. A draft guards nothing yet.
        was = {"draft": "", "approved": "is approved", "modified": "was approved and has changed since"}[contract.status]
        count = f"{len(contract.criteria)} check{'' if len(contract.criteria) == 1 else 's'}"
        losing = f"{contract_id} {was} ({count}): removing it takes that out of every replay." if was else ""
    except ContractError as exc:
        losing = f"{contract_id} cannot be read, so whether it was approved is not known: {exc}."
    if losing and not yes:
        console.print(escape(losing))
        if not is_interactive():
            term.note(console, "warn", "Nothing was removed: nobody is at the terminal to confirm. Pass --yes to remove it.")
            raise typer.Exit(code=2)
        if not typer.confirm("Remove it?", default=False):
            console.print("Nothing was removed.")
            return
    store.remove(contract_id)
    console.print(f"{term.mark('pass')} Removed [bold]{escape(contract_id)}[/] [dim]({escape(str(path))})[/]")
    console.print("[dim]If the file was committed, commit its removal too, or the gate still replays it.[/]")


@contract_app.command("approve")
def contract_approve(
    contract_id: str,
    project_dir: Path = DirOption,
    by: str | None = typer.Option(None, "--by", help="Approver name (default: git user.name)."),
) -> None:
    """Approve a contract at its current content; later edits will need re-approval."""
    console = Console()
    store = ContractStore(project_dir)
    # Said, not refused: the person approving may know that reading a field back is the point.
    for criterion, flags in contract_flags(_load_or_exit(store, contract_id)).items():
        term.note(console, "warn", f"\\[{escape(criterion)}] {FLAG_LABEL}{escape('; '.join(flags))}")
    for gap in contract_gaps(_load_or_exit(store, contract_id)):
        term.note(console, "warn", f"{FLAG_LABEL}{escape(gap)}")
    for line in _load_or_exit(store, contract_id).unchecked_lines():  # approving these checks approves leaving this out
        term.note(console, "warn", f"{UNCHECKED_HEADING} {escape(line)}")
    before = _load_or_exit(store, contract_id)
    refuse_a_bad_look(console, before, store.path_for(contract_id))
    refuse_what_tests_no_goal(console, before, store)
    if before.narrowed:  # said before the approval that settles it
        print_readings(console, before.narrowed)
        console.print()
    if before.unused_lines():
        print_unused(console, before.unused_lines())
        console.print()
    if before.approval is None and before.source != "user" and not approved_in_last_commit(store.project_dir, before.id):
        # The first approval of checks Contexer drafted: nothing was built against them yet (#319).
        note_approval(store.project_dir, before, IntentStore(store.project_dir).digest(before.goal))
    contract = store.approve(contract_id, by)
    assert contract.approval is not None
    console.print(
        f"{term.mark('pass')} Approved [bold]{escape(contract.id)}[/] as {escape(contract.approval.by)} "
        f"[dim](sha256 {contract.approval.sha256[:12]})[/]"
    )
    console.print(f"[dim]Commit {escape(str(store.path_for(contract.id)))} so the gate replays it.[/]")
    for line in left_beside(store, contract):
        term.note(console, "warn", escape(line))


@contract_app.command("draft")
def contract_draft(
    goal: str,
    project_dir: Path = DirOption,
    url: str | None = UrlOption,
    contract_id: str | None = typer.Option(None, "--id", help="Contract id (default: from the goal)."),
    allow_remote: bool = AllowRemoteOption,
    signed_out: bool = SignedOutOption,
) -> None:
    """Compile a goal into a draft contract grounded in the running app's UI."""
    console = Console()
    refuse_unapproved_steps(console, url, allow_remote)  # the draft is tried on the app before anyone has read it
    drafting = compiler_llm(project_dir)
    if drafting is None:  # as `run` stops: what fixed rules write proves nothing of a goal (#538)
        from contexer.cli.test_cli import CHECKS_BY_HAND, GET_A_MODEL

        next_step = f"run {GET_A_MODEL}; then run this again. How to write the checks yourself, without a model: {CHECKS_BY_HAND}"
        term.error(console, "Nothing was drafted", "no model is configured, so nothing can draft checks from the goal", next_step, 2)
        raise typer.Exit(code=2)
    _live_servers(console, project_dir, url, ask=True)
    store = ContractStore(project_dir)
    cid = contract_id or store.unique_id(goal)

    analyzer = GoalAnalyzer(llm_provider=drafting)

    try:
        with (
            ends_at_ctrl_c(console, project_dir, url) as stop,
            term.working(console, "Starting the app" if url is None else "Opening the app") as step,
        ):
            contract, preview, grounding, _ = stop.run(
                draft_on_the_app(
                    project_dir, goal, analyzer, cid, url, on_start_error=partial(say_no_app, console, project_dir), signed_out=signed_out, on_step=step
                )
            )
    except SignInFailed as exc:  # before a model is called, as `run` and `verify` stop on it (#337)
        say_auth_example(console, exc)
        term.error(console, "Nothing was drafted", str(exc), sign_in_remedy(exc.advice, exc.screenshot), 3)
        raise typer.Exit(code=3) from exc
    if contract.nothing_tests_the_goal():
        # A draft of page loads under these descriptions would be approved by somebody. It is not written.
        term.error(console, "No contract was saved", unobservable_parts(contract.unobservable_lines()), INSTEAD_OF_A_RUN, 2)
        raise typer.Exit(code=2)
    path = store.save(contract)
    print_drafted_from(console, grounding.pages, grounding.warning)
    print_checklist(console, contract, seen=grounding.ui_snapshot)
    print_draft_preview(console, preview, analyzer.redraft_line, why_not_tried(contract))
    print_drafted_by(console, analyzer)
    warn_if_weak_draft(console, contract, analyzer.last_error)
    console.print()
    then = f"review it, then contexer contract approve {contract.id}"
    if contract.why_it_fits_every_goal(judged_policy(project_dir, None)):  # which refuses it as it is
        then = f"add a check for the goal to it, then contexer contract approve {contract.id}"
    behind = None if signed_out else ended_on_the_sign_in(_tried_results(preview), goal)
    if behind is not None:  # the app sent the browser on only after the page was read (#407)
        term.note(console, "warn", f"Every check ended on the sign-in page: {escape(behind.why)}.")
        say_auth_example(console, SignInNeeded(behind))
        then = f"do not approve it: {behind.advice.replace('run the command', 'draft')}"
    elif not signed_out and not grounding.warning and (at := ended_on_the_sign_in(_tried_results(preview), goal, in_doubt=True)):
        term.note(console, "warn", escape(made_from_the_sign_in(at.at)))
    term.fields(console, [("Saved", escape(term.path(path))), ("Next", escape(then))], indent=0)


def _load_or_exit(store: ContractStore, ref: str) -> Contract:
    try:
        return store.load(ref)
    except ContractError as exc:
        Console(stderr=True).print(f"[red]✗[/] {escape(str(exc))}")
        raise typer.Exit(code=3) from exc
