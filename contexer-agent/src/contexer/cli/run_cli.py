"""``contexer run``: approve what "done" means, then let Contexer drive the agent to it."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import sys
import webbrowser
from collections.abc import Callable, Coroutine, Sequence
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

import typer
from rich.console import Console

from contexer import procutil
from contexer.agents import CodingAgentAdapter, create_agent
from contexer.agents.lean import Lean
from contexer.agents.opencode_model import NoCodingModel
from contexer.appserver import AppStartError, open_app
from contexer.checkpoint.lock import RunLocked, run_lock
from contexer.checkpoint.shadow import SnapshotError, unsafe_work_tree
from contexer.cli import live_site, stage, term
from contexer.cli.ending import shortened
from contexer.cli.gate_cli import (
    SignedOutOption,
    a_check_for_the_goal,
    compiler_llm,
    data_rows,
    draft_steps,
    from_origin,
    headed_refusal,
    id_for_a_goal,
    judged_policy,
    print_checklist,
    print_draft_preview,
    print_drafted_by,
    print_drafted_from,
    print_readings,
    print_unused,
    refuse_what_tests_no_goal,
    say_auth_example,
    say_no_app,
    sign_in_remedy,
    try_draft,
    warn_if_weak_draft,
    why_not_tried,
)
from contexer.cli.leftover import contract_left, left_line, use_leftover
from contexer.cli.live_server import settle_live_servers
from contexer.cli.restyle_view import refuse_a_bad_look
from contexer.cli.run_approval import (
    ELSEWHERE_QUESTION,
    NOBODY_READ_THEM,
    _ask_approval,
    _edit_contract,
    _from_another_page,
    _not_at_a_terminal,
    _not_shown,
    _numbered,
    approve_unseen,
    flagged_in,
    no_app_passes,
    only_yes_approved,
    say_flagged,
)
from contexer.cli.run_resources import (
    AgentSettingError,
    AttemptsRefused,
    EscalationRefused,
    _estimate,
    _limits_line,
    agent_hint,
    agent_line,
    agent_not_installed,
    bill_line,
    choose_agent,
    coding_cost,
    coding_spend,
    coding_tokens,
    crew_model,
    crew_models,
    escalate_after_for,
    escalation_agent,
    lean_row,
    lean_turn,
    model_origin,
    next_steps,
    repair_rounds,
    run_budget,
)
from contexer.cli.runview import RunView
from contexer.cli.term import escape
from contexer.cli.test_cli import CHECKS_BY_HAND, GET_A_MODEL, ask_reading, is_interactive
from contexer.cli.usage import limit_hint, phase_words
from contexer.config.project import (
    CREW_AGENTS,
    ProjectConfig,
    ProjectConfigError,
    load_project_config,
    load_project_env,
)
from contexer.contract import Contract, ContractError, ContractStore
from contexer.contract.history import approved_in_last_commit
from contexer.contract.kinds import cannot_pass, in_short
from contexer.contract.lint import flagged_lines
from contexer.contract.models import (
    INSTEAD_OF_A_RUN,
    UNCHECKED_HEADING,
    UNOBSERVABLE_HEADING,
    unobservable_parts,
)
from contexer.contract.reading import Narrowed, between_two, left_open_lines
from contexer.contract.store import AUTOMATIC_APPROVAL, AUTOMATIC_APPROVAL_UNSEEN, approved_automatically
from contexer.contract.unproven import drop_replaced, note_approval
from contexer.controller import RunOutcome, RunSettings
from contexer.crew.budget import Budget, unenforceable
from contexer.crew.reviewer import MAX_CASE_CHARS, ReviewNote
from contexer.crew.to_read import A_MODELS
from contexer.evidence import RunDir
from contexer.evidence.otel import export_trace
from contexer.evidence.rundir import TRACE_FILE
from contexer.evidence.test_report import AgentUsage
from contexer.gate import GateDecision, RunResult
from contexer.gate.behind_sign_in import SignInNeeded
from contexer.gate.decision import flaky_policy, running_in_ci
from contexer.gate.grounding import Grounding, read_goal_pages
from contexer.gate.models import records_read_line
from contexer.gate.session import SignInFailed, VerificationSession
from contexer.github.api import GitHubClient, GitHubError, github_token
from contexer.github.handoff import (
    Handoff,
    HandoffError,
    HandoffPlan,
    hand_off,
    nothing_passed,
    own_checks,
    own_work,
    plan_handoff,
    write_token_exposed,
)
from contexer.github.issues import ISSUE_ORIGIN, visible_text
from contexer.github.issues import issue_goal as shown_issue_goal
from contexer.github.status import summarize_stop
from contexer.graph import GraphController, ResumeError
from contexer.graph.context import RunEvent
from contexer.graph.resume_point import FilesNotPutBack, left_asking, settle_left_asking
from contexer.intent.store import IntentStore
from contexer.llm import discovery
from contexer.look.words import widths_said
from contexer.oneline import one_line
from contexer.riskscan import scan_project
from contexer.verification.checks import masked_first
from contexer.verification.runner import CheckRunner
from contexer.workflow.criteria import GoalAnalyzer

LeanOption = typer.Option(
    None,  # `contexer run` and `contexer issue build` take it; unset, `[agent] lean` in contexer.toml decides

    "--lean/--no-lean",
    help="For this run, the coding agent goes without what its turn cannot use: MCP servers (but \\[agent] keep_mcp) "
    "and its tools for skills, to-do lists, sub-agents and web fetching. Fewer tokens at every step. Off unless asked for.",
)


def run(
    goal: str | None = typer.Argument(None, help="What should be true when the work is done."),
    contract_id: str | None = typer.Option(None, "--contract", "-c", help="Run an existing contract instead."),
    project_dir: Path = typer.Option(Path("."), "--dir", "-d", help="Project directory.", file_okay=False),
    url: str | None = typer.Option(None, "--url", "-u", help="Use an app you already run."),
    agent_name: str | None = typer.Option(None, "--agent", help="claude-code (default), codex or opencode."),
    model: str | None = typer.Option(None, "--model", help="Model for the coding agent."),
    attempts: int | None = typer.Option(
        None, "--attempts", min=1, metavar="N", help="Attempts the coding agent gets: the first build and each repair after it (default 3)."
    ),
    rounds: int | None = typer.Option(
        None, "--rounds", min=0, metavar="N", help="The same limit as repair rounds after the first build: --rounds 2 is --attempts 3."
    ),
    budget: float | None = typer.Option(None, "--budget", help="Stop when the agent has spent this many USD."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Approve the checklist without asking; the approval is recorded as not reviewed by a person."),
    no_replay: bool = typer.Option(False, "--no-replay", help="Skip re-checking other approved contracts."),
    open_report: bool = typer.Option(False, "--open", help="Open the HTML report when done."),
    json_output: bool = typer.Option(
        False, "--json", help="Print the run as one JSON event per line and nothing else (needs --yes). For CI and other tools."
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Keep every tool call of the coding agent in the output."),
    headed: bool = typer.Option(False, "--headed", help="Open the browser's window, to watch the checks being replayed."),
    lean: bool | None = LeanOption,
    pr: bool = typer.Option(
        False, "--pr", help="Commit the result to a new branch and open a pull request with the evidence."
    ),
    issue: int | None = typer.Option(
        None, "--issue", min=1, metavar="N", help="Take the goal from this GitHub issue; the pull request closes it."
    ),
    screenshots: bool = typer.Option(
        False,
        "--screenshots",
        help="With --pr or --issue: also push one screenshot per check to a branch of its own and show them in the "
        "pull request. They show your app's data to everyone who can read the repository.",
    ),
    draft_anyway: bool = typer.Option(
        False,
        "--draft-anyway",
        help="With --pr or --issue: open the draft pull request even when none of the goal's checks passed. "
        "Without it such a run stays on a local branch, and at a terminal you are asked.",
    ),
    approve_anyway: bool = typer.Option(
        False,
        "--approve-anyway",
        help="With --yes: approve also checks of which Contexer says that no correct app can pass them. "
        "Without it --yes stops there, before the coding agent starts.",
    ),
    engine: str | None = typer.Option(None, "--engine", hidden=True, help="Removed in 0.5.0: there is one run loop."),
    resume: str | None = typer.Option(
        None, "--resume", metavar="RUN", help="Continue a run that was stopped. With --pr, the checks are shown and approved again first."
    ),
    max_usd: float | None = typer.Option(
        None,
        "--max-usd",
        min=0.01,
        metavar="USD",
        help="One budget in USD for the coding agent and Contexer's agents together.",
    ),
    no_review: bool = typer.Option(
        False, "--no-review", help="Do not read the diff of a passing run before it ends."
    ),
    no_plan: bool = typer.Option(
        False, "--no-plan", help="Do not read the project for a brief before the first coding turn."
    ),
    correct: str | None = typer.Option(
        None, "--correct", help="With --resume: a correction to what done means, applied first."
    ),
    plain: bool = typer.Option(
        False,
        "--plain",
        help="No colour, nothing redrawn, marks as words (ok:, not ok:): one line per event, for a CI log, a pipe or a screen reader.",
    ),
    allow_write_token: bool = typer.Option(
        False,
        "--allow-write-token",
        help="In GitHub Actions, with --pr or --issue: run the coding agent in a job whose token can push. The agent, "
        "and code it writes, can then read that token.",
    ),
    allow_remote: bool = live_site.AllowRemoteOption,
    signed_out: bool = SignedOutOption,
) -> None:
    """Turn a goal into approved checks, have a coding agent build it, prove it, and repair until it passes.

    \b
    Examples:
      contexer run "Tasks can be searched by name"
      contexer run --contract todo-basics --agent opencode
    """
    # With --json nothing is printed but events; an error then goes to stderr (term.error).
    console = Console(quiet=True) if json_output else term.plain_console() if plain else Console()

    def refuse(why: str, next_step: str) -> NoReturn:
        """Nothing ran and nothing was spent. Every error of this command has one form (term.error)."""
        _fail(console, "Not started", why, next_step, code=2)

    goal = goal.strip() if goal else goal  # a goal of only spaces is no goal, not a contract with no goal
    if sum((bool(goal), bool(contract_id), issue is not None, bool(resume))) != 1:
        refuse(
            "give a GOAL, --contract ID, --issue N or --resume RUN: exactly one of them says what to run",
            '`contexer run "what should be true when the work is done"`, or `contexer run --help` for the others.',
        )
    named = ContractStore(project_dir).id_of(goal) if goal else None
    if named:  # an id read as a goal drafts, and builds, something else (#339)
        refuse(*id_for_a_goal("run", named, project_dir))
    try:
        one_engine(engine)
    except typer.BadParameter as exc:
        refuse(exc.message, "drop --engine, or unset CONTEXER_ENGINE, and run again.")
    no_window = headed_refusal(headed)
    if no_window:
        refuse(*no_window)
    if correct and not resume:
        refuse(
            "--correct goes with --resume RUN: it corrects a run that was stopped",
            '`contexer run --resume RUN --correct "..."`; `contexer runs` lists the runs.',
        )
    if screenshots and not (pr or issue is not None):
        refuse(
            "--screenshots goes with --pr or --issue N: the pull request is where they are shown",
            "add --pr, or drop --screenshots.",
        )
    if draft_anyway and not (pr or issue is not None):
        refuse(
            "--draft-anyway goes with --pr or --issue N: it is about the pull request of a run where no check passed",
            "add --pr, or drop --draft-anyway.",
        )
    if approve_anyway and not yes:
        refuse(
            "--approve-anyway goes with --yes: without it you are asked, and y approves the checks as they are",
            "add --yes, or drop --approve-anyway.",
        )
    if json_output and plain:
        refuse(
            "--plain and --json are two forms of output",
            "choose one: --json for a tool that reads events, --plain for a log a person reads.",
        )
    if json_output and not (yes or (resume and not pr)):
        # A resume that ends in a pull request asks for the checks to be approved again.
        refuse(
            "--json cannot stop to ask for an approval",
            "add --yes, or approve the checks first (`contexer contract approve ID`) and pass --contract ID.",
        )
    pr = pr or issue is not None  # work on an issue ends in a pull request that closes it
    ready = prepare(
        console, project_dir, refuse,
        agent_name=agent_name, model=model, attempts=attempts, rounds=rounds, budget=budget, max_usd=max_usd, lean=lean, resume=resume,
        pr=pr, allow_write_token=allow_write_token, no_replay=no_replay, no_review=no_review, no_plan=no_plan, signed_out=signed_out,
    )  # fmt: skip
    project, store, model_for_crew, handoff_plan = ready.project, ready.store, ready.model, ready.handoff_plan
    drafting: Any = None
    if (goal or issue is not None) and model_for_crew is None:
        # No model for the Intent agent: the drafting model alone writes the checks, the 0.4 way. With neither,
        # nothing can: said now, before the issue is read, the app is started or a browser opened. Such a run
        # used to save checks from fixed rules and ask for them to be approved.
        drafting = compiler_llm(project)
        if drafting is None:
            refuse(
                "no model is configured, so nothing can draft checks from the goal",
                f"run {GET_A_MODEL}; then run this again. Checks that are already written need no model: "
                f"`contexer run --contract ID`. How to write them yourself: {CHECKS_BY_HAND}",
            )
    tries_draft = bool(goal) and model_for_crew is None  # `_draft` below; an issue's draft is never tried
    contract: Contract | None = None
    if contract_id:
        try:
            contract = store.load(contract_id)
        except ContractError as exc:
            refuse(str(exc), "`contexer contract list` shows the contracts of this project.")
    # With --yes nobody reads the checks that are drafted or not approved yet; a resume can have some to approve too.
    unread = yes and (contract is None or contract.status != "approved")
    # An approved contract, or a person at the prompt: only an address that cannot be read is refused.
    not_there = live_site.refusal(url, allow_remote) if tries_draft else live_site.unread_refusal(url, allow_remote or not unread)
    if not_there:
        refuse(*not_there)
    if not tries_draft:
        live_site.say_real(console, url)
    ready.settings.live_servers = settle_live_servers(console, project, url, ask=not yes and not json_output and is_interactive())
    draft_id: str | None = None
    graph_preview: RunResult | None = None
    graph_analyzer: GoalAnalyzer | None = None
    grounding: Grounding | None = None  # what a draft made here was grounded on
    if issue is not None:
        goal, draft_id = issue_goal(console, handoff_plan, issue, store)
    if goal:  # checks an earlier run of this goal approved and never built are not approved a second time (#319)
        found = use_leftover(console, store, goal, yes=yes, ask=is_interactive() and not json_output, anyway=approve_anyway)
        contract = _from_issue(store, found, issue) if found is not None else None
    if goal and contract is None and model_for_crew is None:
        # No model for the Intent agent: the checks are drafted the 0.4 way, and approved before the run.
        check_free_quota(console, drafting, ready.agent, yes)
        from_issue = ISSUE_ORIGIN.format(number=issue) if issue is not None else ""
        read: list[Grounding] = []
        try:
            contract, graph_preview, graph_analyzer = _draft(console, project, store, goal, url, drafting, draft_id, from_issue, read, signed_out)
        except SignInFailed as exc:  # the run would stop on it too, after the draft was paid for (#337)
            say_auth_example(console, exc)
            refuse(str(exc), sign_in_remedy(exc.advice, exc.screenshot))
        grounding = read[0] if read else Grounding()
        if not contract.nothing_tests_the_goal():
            contract = _from_issue(store, contract, issue)
    if contract is not None and contract.nothing_tests_the_goal():
        # Before approval, and for a contract approved earlier too: page loads under these descriptions prove nothing of the goal.
        refuse(unobservable_parts(contract.unobservable_lines()), INSTEAD_OF_A_RUN)
    if contract is not None and contract.status == "approved" and (fits := contract.why_it_fits_every_goal(judged_policy(project, None))):
        refuse(fits, a_check_for_the_goal(store.path_for(contract.id)))  # approved by an earlier version; a new one is refused its approval
    say_quota(console, ready, yes, drafts=contract is None and not resume)
    # Of a contract that only an earlier --yes approved: nobody read it (#317).
    unread_pairs = cannot_pass(contract) if contract is not None and contract.approval is not None and approved_automatically(contract.approval.by) else []
    if contract is not None and (contract.status != "approved" or (yes and unread_pairs)):
        # These checks are approved before the run's header is printed, so who builds, and on which model, is said here.
        term.fields(console, [("Agent", agent_line(ready.agent, ready.agent_note))])
        contract = _approve(console, store, contract, yes, graph_preview, graph_analyzer, grounding, anyway=approve_anyway)
    elif contract is not None and unread_pairs:
        term.note(console, "warn", escape(only_yes_approved(store, contract.id, unread_pairs)))
    drive(
        console, ready, contract, url=url, yes=yes, goal=goal, draft_id=draft_id, resume=resume, correct=correct, issue=issue, pr=pr,
        json_output=json_output, verbose=verbose, headed=headed, open_report=open_report, screenshots=screenshots, draft_anyway=draft_anyway,
        approve_anyway=approve_anyway,
    )  # fmt: skip


@dataclass
class Ready:
    """What a run needs before anything is spent, for every command that starts one: who builds, within which limits."""

    project: Path
    config: ProjectConfig
    store: ContractStore
    agent: CodingAgentAdapter
    agent_note: str
    settings: RunSettings
    stronger: CodingAgentAdapter | None  # the second coding model, when one is set
    budget: Budget
    model: Any  # of Contexer's own agents; None without one
    models: dict[str, Any]
    called: list[Any]  # the models Contexer's agents may call
    handoff_plan: HandoffPlan | None  # with --pr


def prepare(
    console: Console,
    project_dir: Path,
    refuse: Callable[[str, str], NoReturn],
    *,
    agent_name: str | None = None,
    model: str | None = None,
    attempts: int | None = None,
    rounds: int | None = None,
    budget: float | None = None,
    max_usd: float | None = None,
    lean: bool | None = None,
    resume: str | None = None,
    pr: bool = False,
    allow_write_token: bool = False,
    no_replay: bool = False,
    no_review: bool = False,
    no_plan: bool = False,
    signed_out: bool = False,
) -> Ready:
    """Settle who builds and what may be spent, and ``refuse`` what cannot work, before anything is drafted, opened or paid for."""
    project = project_dir.resolve()
    if shutil.which("git") is None:
        refuse(
            "git is not installed, and Contexer snapshots your project with git before an agent touches it",
            "install git, then run again.",
        )
    unsafe = unsafe_work_tree(project)
    if unsafe:
        refuse(unsafe, "run Contexer in your app's folder, or pass --dir PATH.")
    for risk in scan_project(project):  # before anything is spent; a warning, never a refusal
        term.note(console, "warn", escape(risk.message))
    handoff_plan: HandoffPlan | None = None
    if pr:
        try:
            handoff_plan = plan_handoff(project, resumed=resume or "")  # before anything is spent
        except HandoffError as exc:
            _fail(
                console,
                "Cannot open a pull request",
                str(exc),
                "set that right and run again, or run without --pr: the result then stays in the project folder.",
                code=3,
            )
        for warning in handoff_plan.warnings:  # said now: the pull request is opened many minutes from here
            term.note(console, "warn", escape(warning))
        exposed = _write_token_exposed(handoff_plan, allow_write_token)
        if exposed:
            remedy = (
                "build in a job whose token cannot push (`contexer init --issues` writes such a workflow for issues), "
                "or pass --allow-write-token to run the agent beside this token on purpose."
            )
            summarize_stop(f"{exposed} Nothing was started. To go on, {remedy}")
            refuse(f"{exposed[0].lower()}{exposed[1:].rstrip('.')}", remedy)
    load_project_env(project)  # model keys for the drafting model and the coding agent
    try:
        config = load_project_config(project)
    except ProjectConfigError as exc:
        refuse(str(exc), "correct contexer.toml, then run again.")
    left = _left_by_a_kill(project, resume or "")  # before a draft is paid for; the run asks once more when it starts
    if left:
        refuse(left, "do one of these first.")
    store = ContractStore(project)
    chosen_agent, chosen_model = choose_agent(config.agent, agent_name, model)
    try:
        agent = create_agent(chosen_agent, chosen_model, compiler=config.compiler)
    except NoCodingModel as exc:  # before anything is drafted or spent: OpenCode is never left to a model nobody chose
        refuse(exc.why, exc.remedy)
    except ValueError as exc:
        if chosen_agent == "scripted":  # the agent's name was right; its file of turns was not
            refuse(str(exc), 'write the turns as a JSON list of file writes, for example [{"app.js": "..."}], and name the file with --model.')
        refuse(str(exc), "--agent takes claude-code, codex or opencode; `contexer doctor` shows which are installed.")
    missing = agent_not_installed(agent.name, config.agent, agent_name)  # before anything is drafted or spent
    if missing:
        refuse(*missing)
    agent_note = model_origin(agent, config.agent, agent_name, model)
    try:
        limit = repair_rounds(config.agent, rounds=rounds, attempts=attempts)
    except AttemptsRefused as exc:
        refuse(exc.why, exc.remedy)
    settings = RunSettings(
        max_repair_rounds=limit,
        budget_usd=budget if budget is not None else config.agent.budget_usd,
        turn_timeout=config.agent.turn_timeout,
        silence_timeout=config.agent.silence_timeout,
        call_timeout=config.agent.call_timeout,
        command_timeout=config.review.command_timeout,
        prove_notes=config.review.prove_notes,
        repair_notes=config.review.repair_notes,
        double_click=config.review.double_click,
        look=config.look.mode,
        judged_policy=config.gate.judged,
        flaky_policy=flaky_policy(config.gate.flaky, in_ci=running_in_ci(), run=True),
        replay_others=not no_replay,
        signed_out=signed_out,
        review=not no_review,
        plan=not no_plan,
        agent_steps={name: cap for name in CREW_AGENTS if (cap := config.agents.for_agent(name).max_steps)},
    )
    try:  # before anything is spent: a second coding model that could never take a turn
        stronger = escalation_agent(config.agent, chosen_agent, agent, rounds=settings.max_repair_rounds)
        settings.escalate_after = escalate_after_for(config.agent, settings.max_repair_rounds)
    except EscalationRefused as exc:
        refuse(exc.why, exc.remedy)
    # Decided once, before the first turn. A resumed run keeps what it was started with (graph/resume_point.py).
    from contexer.graph.resume_point import started_lean  # the checkpoint is read only for a resume

    started = Lean.from_json(started_lean(project, resume)) if resume else None
    if resume and lean is not None and lean != (started is not None):
        was = "lean" if started is not None else "not lean"
        term.note(console, "warn", f"{escape(resume)} was started {was} and stays so: a set of tools that changed inside a session would lose the provider's cache.")
    lean_turn(agent, stronger, project, config.agent, lean, resuming=bool(resume), started=started)
    crew_budget = run_budget(config, max_usd)
    model_for_crew = crew_model(
        project,
        on_refused=lambda why: term.note(
            console, "warn", f"{escape(why)} Contexer's own agents are off for this run, and fixed rules decide each next step."
        ),
    )
    try:  # before anything is spent: a model the project names and Contexer cannot build
        models_for_crew = (
            crew_models(project, config, default_provider=config.compiler.provider, agents=RUN_AGENTS)
            if model_for_crew is not None
            else {}
        )
    except AgentSettingError as exc:
        refuse(str(exc), "correct the model under [agents] in contexer.toml, or remove the line to use the default model.")
    # Before anything is spent: a dollar limit that would count unknown spend as 0 is refused, not ignored.
    called = [models_for_crew.get(name) or model_for_crew for name in RUN_AGENTS] if model_for_crew is not None else []
    cannot_keep = unenforceable(crew_budget, models=called, coding_agent="" if agent.reports_cost else agent.name)
    if cannot_keep:
        why, _, remedy = cannot_keep.partition(". ")  # the sentence that says what, then the one that says what to do
        refuse(why, remedy or "remove the limit, or set what it needs, and run again.")
    return Ready(
        project=project, config=config, store=store, agent=agent, agent_note=agent_note, settings=settings, stronger=stronger,
        budget=crew_budget, model=model_for_crew, models=models_for_crew, called=called, handoff_plan=handoff_plan,
    )  # fmt: skip


def say_quota(console: Console, ready: Ready, yes: bool, *, drafts: bool) -> None:
    """The estimate's count of model calls, against what is left of a free daily allowance."""
    if ready.model is not None:
        ceiling = _estimate(ready.settings, ready.budget, True, drafts, project=ready.project).model_calls
        check_free_quota(console, None, ready.agent, yes, crew=ready.model, needed=ceiling)


def drive(
    console: Console,
    ready: Ready,
    contract: Contract | None,
    *,
    url: str | None,
    yes: bool,
    goal: str | None = None,
    draft_id: str | None = None,
    resume: str | None = None,
    correct: str | None = None,
    issue: int | None = None,
    pr: bool = False,
    json_output: bool = False,
    verbose: bool = False,
    headed: bool = False,
    open_report: bool = False,
    screenshots: bool = False,
    draft_anyway: bool = False,
    approve_anyway: bool = False,
    spent: Sequence[AgentUsage] = (),
) -> None:
    """Run it, show it and hand it over. It ends the command with the run's exit code.

    ``spent``: what an agent used for this run before it began, such as the designer of ``contexer deslop``.
    """
    store = ready.store
    outcome = execute_graph(
        console,
        ready.project,
        ready.agent,
        store,
        ready.settings,
        url,
        model=ready.model,
        models=ready.models,
        budget=ready.budget,
        yes=yes,
        contract=contract,
        goal=goal,
        contract_id=draft_id,
        resume=resume,
        reapprove=pr,  # a resume that ends in a pull request shows the checks and asks again
        correction=correct,
        origin=ISSUE_ORIGIN.format(number=issue) if issue is not None else "",
        json_output=json_output,
        verbose=verbose,
        escalation=ready.stronger,
        agent_note=ready.agent_note,
        headed=headed,
        spent=spent,
        approve_anyway=approve_anyway,
    )
    from contexer.llm.agent_cli import ClaudeCodeChatModel

    outcome.crew_on_plan = any(isinstance(m, ClaudeCodeChatModel) for m in ready.called)
    final = store.load(outcome.contract_id) if outcome.contract_id and store.exists(outcome.contract_id) else None
    _finish(
        console, outcome, final, ready.handoff_plan, pr, issue, open_report, json_output,
        screenshots=screenshots, yes=yes, draft_anyway=draft_anyway, project=ready.project,
    )  # fmt: skip


def _finish(
    console: Console,
    outcome: RunOutcome,
    contract: Contract | None,
    handoff_plan: HandoffPlan | None,
    pr: bool,
    issue: int | None,
    open_report: bool,
    json_output: bool = False,
    screenshots: bool = False,
    yes: bool = False,
    draft_anyway: bool = False,
    project: Path | None = None,
) -> None:
    """Hand the result off if asked, print it, and exit with the outcome's code."""
    handoff: Handoff | None = None
    handoff_error: str | None = None
    if handoff_plan is not None and contract is not None and outcome.terminal not in _NO_HANDOFF:
        ask = not yes and not json_output
        # Only when something could be pushed, and first: a no here leaves nothing to ask about the files.
        unproven = bool(outcome.changed_files) and handoff_plan.remote is not None and nothing_passed(outcome, contract)
        publish_unproven = draft_anyway or (unproven and _publish_unproven(console, own_checks(outcome, contract)[1], ask=ask))
        publish_own = (not unproven or publish_unproven) and _publish_own_work(console, own_work(handoff_plan, outcome), ask=ask)
        with stage.handing_over(console, "Committing the work to a branch and opening a pull request"):
            try:
                handoff = hand_off(
                    handoff_plan, outcome, contract, issue=issue, screenshots=screenshots, own_work_allowed=publish_own,
                    unproven_allowed=publish_unproven,
                )  # fmt: skip
            except HandoffError as exc:
                handoff_error = str(exc)
    _render(console, outcome, handoff, handoff_error, pr, next_step=issue is None)
    left = left_line(project, outcome, contract) if project is not None else ""
    if left:
        term.fields(console, [("Contract", escape(left))])
    # Only when OTEL_EXPORTER_OTLP_ENDPOINT is set in the environment; a failure is a sentence, never an exit code.
    sent = export_trace(Path(outcome.run_dir, TRACE_FILE), run_id=outcome.run_id, terminal=outcome.terminal) if outcome.run_dir else ""
    if sent:
        console.print(f"[dim]{escape(sent)}[/dim]")
    if json_output:
        emit_json(
            {
                "event": "end",
                "at": round(outcome.duration_seconds, 2),
                "run_id": outcome.run_id,
                "terminal": outcome.terminal,
                "reason": outcome.reason,
                "exit_code": outcome.exit_code,
                "attempts": len(outcome.attempts),
                "best_attempt": outcome.best_attempt,
                # The count the terminal, the report and `runs show` give: proven of every check replayed.
                "checks_proven": outcome.final.decision.verified if outcome.final is not None else None,
                "checks": outcome.final.decision.total if outcome.final is not None else None,
                "cost_usd": coding_cost(outcome),
                "crew_cost_usd": outcome.crew_cost_usd,
                # What reading the diff found; what was measured on the pages is counted apart.
                "review_notes": sum(1 for note in outcome.review if note.source != "browser"),
                "look_notes": sum(1 for note in outcome.review if note.source == "browser"),
                # What a run that succeeded does not know (a project command that did not finish, a coding turn
                # stopped at its time limit). Empty for a clean run; the same sentences end `reason`.
                "caveats": outcome.caveats,
                # The sentence of the goal the run's review disputes, '' for none: it changes no exit code (#314).
                "disputed": outcome.disputed,
                # Where the checks are for the smaller of two readings of the goal: the ones nobody was asked about, the
                # ones a person approved, and the other choices of the draft. Empty for none; none changes the exit code (#371).
                "narrowed": [reading.model_dump() for reading in outcome.narrowed],
                "approved_readings": [reading.model_dump() for reading in outcome.approved_readings],
                "assumed": outcome.assumed,
                # Fields of a form on the page that no check changes, one sentence for a form; empty for none (#409).
                "unused_fields": outcome.unused_fields,
                # What was flagged in the checks as they were approved, and the ones no correct app can pass (#317).
                "approved_flags": outcome.approved_flags,
                "approved_cannot_pass": [one.model_dump() for one in outcome.approved_cannot_pass],
                # What a person has to read before merging, one short line each; empty for nothing (#355).
                "read_first": outcome.read_first,
                # The coding agent's tool calls that named a path under Contexer's own records (#301).
                "records_read": outcome.records_read,
                # The approved contract a run that did not succeed leaves in the project; null otherwise (#319).
                "contract_left": contract_left(outcome, contract) or None,
                "report": str(Path(outcome.run_dir, "report.html")),
                "pull_request": handoff.url if handoff is not None else None,
                "draft": handoff.draft if handoff is not None else None,
                "handoff_note": (handoff.note.strip() if handoff is not None else handoff_error) or None,
            }
        )
    if open_report:
        webbrowser.open(Path(outcome.run_dir, "report.html").resolve().as_uri())
    raise typer.Exit(code=outcome.exit_code)


def _from_issue(store: ContractStore, contract: Contract, issue: int | None) -> Contract:
    """A contract drafted from an issue says so, so its goal is quoted as data in every prompt."""
    if issue is None:
        return contract
    marked = contract.model_copy(update={"origin": ISSUE_ORIGIN.format(number=issue)})
    store.save(marked)
    return marked


def one_engine(flag: str | None) -> None:
    """Until 0.5.0 ``--engine`` and ``CONTEXER_ENGINE`` chose between two loops. Naming the one that is left still works."""
    for source, name in (("--engine", flag), ("CONTEXER_ENGINE", os.environ.get("CONTEXER_ENGINE"))):
        if name and name.strip().lower() != "graph":
            raise typer.BadParameter(
                f"{source} is '{name.strip()}'. The classic engine was removed in 0.5.0 and there is one run loop now: drop {source}."
            )



def _take_lock(console: Console, activity: Any, agent: CodingAgentAdapter, project: Path, run: str) -> ExitStack:
    """Hold the project's run lock until the returned stack is closed. Exits with a plain sentence if another run has it."""
    stack = ExitStack()
    try:
        stack.enter_context(run_lock(project, run))
    except RunLocked as exc:
        activity.stop()
        agent.close()
        why, _, wait = str(exc).partition(". ")  # the lock's message says who holds it, then what to do
        _fail(console, "Not started", why, wait or "run again when that run has ended.", code=2)
    return stack


def _left_by_a_kill(project: Path, resumed: str) -> str:
    """Why nothing may start while a killed run's files are not back (#370), or ''. Changes nothing.

    Asked under the run lock: a run that is working has the same marker for the seconds it asks the code as it was found,
    and that one is refused as a run that is working (``_take_lock``).
    """
    if left_asking(project, resumed) is None:
        return ""
    try:
        with run_lock(project):
            settle_left_asking(project, resumed, look_only=True)
    except FilesNotPutBack as exc:
        return str(exc)
    except (RunLocked, SnapshotError):  # said when the run takes the lock and its first snapshot
        return ""
    return ""


def _snapshot_failed(console: Console, activity: Any, exc: Exception) -> NoReturn:
    """Contexer snapshots the project with git. When that fails there is nothing safe to go on with."""
    activity.stop()
    hint = "install git and run again." if shutil.which("git") is None else "your files are as the last step left them; `contexer runs` lists what was saved."
    _fail(console, "Could not snapshot the project", str(exc), hint, code=3)


def _fail(console: Console, what: str, why: str, next_step: str, code: int) -> NoReturn:
    """Say an error in the one form (term.error) and exit with its code."""
    term.error(console, what, why, next_step, code)
    raise typer.Exit(code=code)


def emit_json(event: dict[str, Any]) -> None:
    """One event as one line on stdout. ASCII only, so no terminal's encoding can break a line."""
    sys.stdout.write(json.dumps(event, ensure_ascii=True, default=str) + "\n")
    sys.stdout.flush()



# The agents `contexer run` uses. The Tester and the Challenger belong to `contexer test`.
RUN_AGENTS = ("intent", "planner", "triage", "diagnoser", "reviewer")



def _asker(
    console: Console, activity: Any, yes: bool, store: ContractStore | None = None, *, anyway: bool = False
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """How a run puts its questions to the person at the terminal. ``anyway``: with ``yes``, also checks no correct app can pass."""

    def approve(request: dict[str, Any]) -> dict[str, Any]:
        title = "The checks changed" if request.get("changed") else "Checks drafted from the goal"
        if request.get("again"):
            # A resume that ends in a pull request: the run's folder is in the project, so the approval is asked again.
            title = "Approve these checks again"
        term.section(console, title, "what will count as done")
        pages = request.get("drafted_from")
        approved_by = str(request.get("approved_by") or "")  # of a resume: who said yes to these checks before
        # No page of the app was read: said first, with why, and a yes is asked about a second time.
        unseen = (isinstance(pages, list) and not pages) or approved_by == AUTOMATIC_APPROVAL_UNSEEN
        no_app = str(request.get("no_app") or "")
        # A page the goal names was answered with another one; held: a yes is asked about again, and --yes is none.
        elsewhere = str(request.get("drafted_warning") or "")
        held = bool(request.get("drafted_held"))
        if isinstance(pages, list):  # absent when these checks were not drafted in this run
            print_drafted_from(console, [str(page) for page in pages], elsewhere)
        if unseen and no_app:
            term.note(console, "warn", escape(no_app))
            console.print()
        checks = [str(line) for line in request.get("checks", [])]
        _numbered(console, checks)
        print_readings(console, [Narrowed.model_validate(reading) for reading in request.get("narrowed", [])])
        print_unused(console, [str(line) for line in request.get("unused_fields", [])])
        assumptions = [str(a) for a in request.get("assumptions", [])]
        if assumptions:
            console.print()
            console.print("  [dim]Assumed without asking:[/]")
            term.bullets(console, [escape(a) for a in assumptions], indent=4)
        unchecked = [str(line) for line in request.get("unchecked", [])]
        if unchecked:
            # Not dimmed like the assumptions: approving these checks approves leaving these sentences out.
            console.print()
            console.print(f"  [yellow]{UNCHECKED_HEADING}[/]")
            term.bullets(console, [escape(line) for line in unchecked], indent=4)
        not_checked = [str(line) for line in request.get("not_checked", [])]
        if not_checked:
            # Apart from the checks: nothing above proves these, and approving the checks does not claim them.
            console.print()
            console.print(f"  [yellow]{UNOBSERVABLE_HEADING}[/]")
            term.bullets(console, [escape(line) for line in not_checked], indent=4)
        if no_app and not unseen:
            console.print()
            term.note(console, "warn", escape(no_app))
        console.print()
        if little := str(request.get("shows_little") or ""):
            term.note(console, "warn", escape(little))
        flagged = flagged_in(request, store)
        say_flagged(console, flagged)
        contract_id = str(request.get("contract_id") or "")
        if held and (yes or not is_interactive()):
            why, next_step = _from_another_page(contract_id, elsewhere)
            term.note(console, "warn", escape(f"Not approved: {why} Or {next_step}"))
            return {"approve": False, "why": f"The checks were not approved, so nothing was built: {why}"}
        # Of a resume: a person who approved these checks has read their flags.
        read = bool(approved_by) and not approved_automatically(approved_by)
        if yes and flagged.cannot_pass and not (anyway or read) and store is not None:
            why, next_step = no_app_passes(store, contract_id, flagged.cannot_pass)
            term.note(console, "warn", escape(f"Not approved: {why} Next: {next_step}"))
            built = "" if request.get("again") else "The checks were not approved, so nothing was built: "
            return {"approve": False, "why": f"{built}{why} Next: {next_step}"}
        if yes:
            return {"approve": True, "by": AUTOMATIC_APPROVAL_UNSEEN if unseen else AUTOMATIC_APPROVAL}
        if console.quiet:
            why, next_step = _not_shown(contract_id)
            built = "" if request.get("again") else "The checks were not approved, so nothing was built: "
            return {"approve": False, "why": f"{built}{why}. Next: {next_step}"}
        if not is_interactive():
            why, next_step = _not_at_a_terminal(contract_id)
            term.note(console, "warn", escape(f"Not approved: {why}. Next: {next_step}"))
            return {"approve": False}
        if approved_automatically(approved_by):
            console.print(f"  {NOBODY_READ_THEM}")
        path = store.path_for(contract_id) if store is not None else None
        drafted: bytes | None = None
        while True:
            kind, text = _ask_approval(console, again=bool(request.get("again")), checks=checks)
            if kind == "correction":
                return {"correction": text}
            if kind == "reject" and path is not None and drafted is not None and path.read_bytes() != drafted:
                # The run puts back what defines done when nobody approved the change; said here, as what it is.
                path.write_bytes(drafted)
                console.print("  The edit was not approved, so the contract is back as it was drafted.")
            if kind == "approve" and unseen and not approve_unseen(console):
                kind = "reject"
            if kind == "approve" and held and not approve_unseen(console, ELSEWHERE_QUESTION):
                kind = "reject"
            if kind != "edit":
                return {"approve": kind == "approve"}
            if path is None or store is None or not path.is_file():
                console.print("  This contract is not a file in the project, so there is nothing to open.")
                continue
            drafted = path.read_bytes() if drafted is None else drafted
            edited = _edit_contract(console, store, contract_id)
            if edited is not None:
                term.section(console, "The checks as you edited them", "what will count as done")
                checks = flagged_lines(edited)
                _numbered(console, checks)
                print_readings(console, edited.narrowed)
                print_unused(console, edited.unused_lines())
                if edited.unchecked_lines():  # compared again with the checks as they are now
                    console.print()
                    console.print(f"  [yellow]{UNCHECKED_HEADING}[/]")
                    term.bullets(console, [escape(line) for line in edited.unchecked_lines()], indent=4)
                if edited.unobservable_lines():
                    console.print()
                    console.print(f"  [yellow]{UNOBSERVABLE_HEADING}[/]")
                    term.bullets(console, [escape(line) for line in edited.unobservable_lines()], indent=4)
                console.print()
                say_flagged(console, in_short(edited))

    def ask(request: dict[str, Any]) -> dict[str, Any]:
        activity.stop()
        with term.waiting(console):
            return answer(request)

    def answer(request: dict[str, Any]) -> dict[str, Any]:
        if request.get("kind") == "approve":
            return approve(request)
        if request.get("kind") == "reading":
            # Before the checks are shown: the answer decides what they are.
            term.section(console, "Before the checks", "the goal can be read two ways")
            return {"answers": [ask_reading(Narrowed.model_validate(reading)) for reading in request.get("readings", [])]}
        attempt = request.get("attempt")
        term.section(console, f"A question after attempt {attempt}", "the run is waiting for you")
        console.print(f"  {escape(str(request.get('question') or 'How should this continue?'))}")
        failing = [str(f) for f in request.get("failing", [])]
        if failing:
            console.print(f"  [dim]Failing: {escape(', '.join(failing))}[/]")
        console.print()
        typed = typer.prompt(
            "Your answer (Enter lets the run decide, `stop` ends it)", default="", show_default=False
        ).strip()
        if typed.lower() == "stop":
            return {"stop": True}
        return {"answer": typed}

    return ask


class _CtrlC:
    """What Ctrl+C does while a run is under way.

    The first press stops the run in order: the engine stops the app and the agent, keeps the unfinished
    work as a snapshot and puts the project back (graph/engine.py). Python's own handling raises
    KeyboardInterrupt at a second press wherever the program is, and that can be in the middle of putting
    the files back. So from the first press on, a press is answered with a line and changes nothing: the
    stop that is under way ends with the project whole and the run lock released.

    At a question to the person Ctrl+C leaves the question, as it does anywhere, and the run stops in order.

    SIGTERM (``kill``, CI cancelling a job, a hook host at its limit) and SIGHUP (the terminal closed) stop
    the run the same way: by default they end Contexer on the spot, and on POSIX the dev server and the
    agent, each a session of its own, would go on running. A SIGHUP that ``nohup`` ignores stays ignored.
    """

    def __init__(self, console: Console, activity: Any) -> None:
        self.console = console
        self.activity = activity
        self.asking = False
        self.stopping = False
        self._task: asyncio.Task[Any] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._before: dict[int, Any] = {}

    def install(self) -> None:
        try:
            for sig in [int(signal.SIGINT), *procutil.termination_signals()]:
                before = signal.getsignal(sig)
                if sig != signal.SIGINT and before == signal.SIG_IGN:
                    continue
                signal.signal(sig, self._pressed)
                self._before[sig] = before
        except ValueError:  # not the main thread: Ctrl+C does not arrive here
            pass

    def remove(self) -> None:
        for sig, before in self._before.items():
            if before is None:
                before = signal.default_int_handler if sig == signal.SIGINT else signal.SIG_DFL
            signal.signal(sig, before)
        self._before = {}
        procutil.STOPPING.clear()  # after the handlers: no press can set it again

    async def watch(self, run: Coroutine[Any, Any, RunOutcome]) -> RunOutcome:
        """Run ``run`` as the task the first press cancels."""
        self._loop, self._task = asyncio.get_running_loop(), asyncio.current_task()
        return await run

    def at_a_question(self, ask: Callable[[dict[str, Any]], dict[str, Any]]) -> Callable[[dict[str, Any]], dict[str, Any]]:
        def asked(request: dict[str, Any]) -> dict[str, Any]:
            self.asking = True
            try:
                return ask(request)
            finally:
                self.asking = False

        return asked

    def _pressed(self, signum: int, _frame: Any) -> None:
        if signum == getattr(signal, "SIGHUP", None):
            procutil.leave_the_terminal()  # the terminal is gone: what the stop says must not fail on it
        if self.asking:
            self.stopping = True
            raise KeyboardInterrupt
        if self._task is None or self._loop is None:  # the run has not begun: nothing to put back
            raise KeyboardInterrupt
        if self._task.done():  # the run is over; what is left releases the project
            return
        if self.stopping:
            term.note(
                self.console,
                "warn",
                "Still stopping. Ctrl+C does not cut that short, so the project is never left half restored.",
            )
            return
        self.stopping = True
        self.activity.stop()
        # What the project is left as is known at the end, and said there: here both are possible.
        term.note(
            self.console,
            "warn",
            "Stopping: the agent is stopped and its unfinished work is kept. What stays in the project is the best attempt so far, or the project as it was.",
        )
        self._loop.call_soon_threadsafe(self._task.cancel)
        procutil.STOPPING.set()  # a wait for the app holds the loop: it looks here (procutil.leave_if_stopping)


def execute_graph(
    console: Console,
    project: Path,
    agent: CodingAgentAdapter,
    store: ContractStore,
    settings: RunSettings,
    url: str | None = None,
    *,
    model: Any = None,
    budget: Budget | None = None,
    yes: bool = False,
    contract: Contract | None = None,
    goal: str | None = None,
    contract_id: str | None = None,
    resume: str | None = None,
    reapprove: bool = False,
    correction: str | None = None,
    on_progress: Callable[[str, str], None] | None = None,
    origin: str = "",
    models: dict[str, Any] | None = None,
    json_output: bool = False,
    verbose: bool = False,
    escalation: CodingAgentAdapter | None = None,
    agent_note: str = "",
    headed: bool = False,
    spent: Sequence[AgentUsage] = (),
    approve_anyway: bool = False,
) -> RunOutcome:
    """One run: it can wait for an approval or an answer, be stopped, and be resumed.

    ``headed``: the browser that replays the checks has a window, for a person who wants to watch it.

    ``escalation`` is the same coding agent on ``[agent] escalate_model`` (``run_resources.escalation_agent``).
    ``agent_note`` is where the coding agent's model came from (``run_resources.model_origin``): the header
    says it beside the model, before any check is approved inside the run.
    """
    from contexer.llm.chat import describe_model

    others = [c for c in store.list() if c.status == "approved"] if settings.replay_others else []
    subject = f"Resuming {resume}" if resume else (contract.goal if contract is not None else goal or "")
    term.header(console, "run", subject.splitlines()[0] if subject else "")
    decides = (
        f"{escape(describe_model(model))} [dim]for Contexer's own agents[/]"
        if model is not None
        else "[dim]none for Contexer's own agents, so fixed rules decide each next step (`contexer setup` adds one)[/]"
    )
    term.fields(
        console,
        [
            ("Agent", agent_line(agent, agent_note) + _then_model(escalation, settings)),
            ("Model", decides),
            # Who does what, before anything starts (issue 233): the tool calls that follow are the coding agent's.
            (
                "Roles",
                f"{escape(agent.name)} writes the code [dim]·[/] Contexer guides it and checks the result, and never edits "
                "your code [dim]·[/] Chromium replays the checks",
            ),
            ("Limits", _limits_line(agent, settings, budget, model is not None)),
            ("Lean", lean_row(agent.lean)),  # what the coding agent goes without for this run; no row when it is not lean
            (
                "Estimate",
                escape(_estimate(settings, budget, model is not None, contract is None and not resume, model, models, project).describe()),
            ),
        ],
    )
    # The run is drawn from its events: lines that stay, and in a terminal a block that is redrawn (cli/runview.py).
    # With --json the same events are printed, one object per line, and nothing is drawn.
    activity = RunView(
        console,
        verbose=verbose,
        project=project,
        goal=subject,
        drafts=contract is None and not resume,
        max_attempts=settings.max_repair_rounds + 1,
        budget_usd=settings.budget_usd,
        agent=agent.describe(),
    )

    def on_detail(event: RunEvent) -> None:
        if not json_output:
            activity.handle(event)
        elif event.kind != "end":  # the last line is written when the hand-off is known too
            emit_json(event.as_json())

    stop = _CtrlC(console, activity)
    if json_output:
        emit_json(
            {
                "event": "run-start",
                "at": 0.0,
                "agent": agent.describe(),
                "engine": "graph",
                "goal": subject,
                "resume": resume,
                "attempts": settings.max_repair_rounds + 1,
                "repair_rounds": settings.max_repair_rounds,
                "model": describe_model(model) if model is not None else None,
                # What a lean run turned off in the coding agent, as names; null when the run is not lean.
                "lean": agent.lean.as_json() if agent.lean is not None else None,
            }
        )
    controller = GraphController(
        project,
        agent,
        settings,
        url=url,
        on_event=on_progress,
        on_detail=on_detail,
        model=model,
        ask=stop.at_a_question(_asker(console, activity, yes, store, anyway=approve_anyway)),
        # Triage may stop to ask only when a person is at the terminal; an approval is always asked for.
        can_ask=not yes and is_interactive(),
        budget=budget,
        models=models,
        escalation=escalation,
        runner=CheckRunner(trace="on-failure", headless=not headed),
        spent=spent,
    )
    held = _take_lock(console, activity, agent, project, resume or "")
    stop.install()
    try:
        if resume:
            outcome = asyncio.run(stop.watch(controller.resume(resume, correction=correction, reapprove=reapprove)))
        elif contract is not None:
            outcome = asyncio.run(stop.watch(controller.run(contract, others)))
        else:
            outcome = asyncio.run(
                stop.watch(controller.run_goal(goal or "", others=others, contract_id=contract_id, origin=origin))
            )
    except SnapshotError as exc:
        _snapshot_failed(console, activity, exc)
    except FilesNotPutBack as exc:
        activity.stop()
        _fail(console, "Not started", str(exc), "do one of these first.", code=2)
    except ResumeError as exc:
        activity.stop()
        _fail(console, "Cannot resume", str(exc), "`contexer runs` lists the runs of this project and how each ended.", code=2)
    except (KeyboardInterrupt, typer.Abort, asyncio.CancelledError):
        activity.stop()
        if controller.last_outcome is None:  # stopped before the first snapshot
            _fail(
                console,
                "Stopped",
                "the run was stopped before its first snapshot, so nothing was changed",
                "run the same command to start again.",
                code=130,
            )
        outcome = controller.last_outcome
    finally:
        activity.stop()
        agent.close()
        if escalation is not None:
            escalation.close()
        held.close()
        stop.remove()  # last: a press while the lock is released must not skip releasing it
    return outcome


def _then_model(escalation: CodingAgentAdapter | None, settings: RunSettings) -> str:
    """The second coding model beside the agent in a run's header, or '' when the run has one model."""
    if escalation is None:
        return ""
    after = settings.escalate_after
    return f" [dim]· then {escape(escalation.model or '')} after {after} repair{'' if after == 1 else 's'} that did not help[/]"


# How a run ended when nothing is committed or pushed: the files were put back, not finished.
_NO_HANDOFF = ("tampered", "cancelled", "internal_error")


def _publish_unproven(console: Console, checks: int, *, ask: bool) -> bool:
    """Whether the person said a run in which none of the goal's checks passed may be pushed as a draft (#310).

    Asked once, at a terminal only. With --yes, --json or nobody there the answer is no, unless --draft-anyway
    said yes before the run: the hand-over then keeps the work on a local branch and its note has the command
    that pushes it (``github/handoff.py: nothing_passed``).
    """
    if not ask or not is_interactive():
        return False
    console.print()
    said = f"None of this goal's {checks} checks passed" if checks != 1 else "This goal's one check did not pass"
    term.note(console, "warn", f"[bold yellow]{said}[/]")
    console.print(
        "  A pull request would publish code that fails its own checks, as a draft whose title says so.\n"
        "  With no, the work stays on a local branch and nothing is pushed."
    )
    with term.waiting(console):
        return typer.confirm("Open the draft pull request anyway?", default=False)


def _publish_own_work(console: Console, files: list[str], *, ask: bool) -> bool:
    """Whether the person said the files they had untracked before the run may be pushed, whole (#305).

    Asked once, at a terminal only. With --yes, --json or nobody there the answer is no: the hand-over then
    keeps the work on a local branch and its note says how to go on (``github/handoff.py: own_work``).
    """
    if not files or not ask or not is_interactive():
        return False
    one = len(files) == 1
    named = ", ".join(files[:5]) + (f" and {len(files) - 5} more" if len(files) > 5 else "")
    console.print()
    term.note(console, "warn", f"[bold yellow]{'A file' if one else 'Files'} of yours that {'is' if one else 'are'} not in git[/]")
    console.print(
        f"  {escape(named)} {'was' if one else 'were'} in the project before the run, untracked, and the run changed "
        f"{'it' if one else 'them'}.\n  A pull request would publish all of {'it' if one else 'them'}, not only the changed "
        "lines. With no, the work stays on a local branch."
    )
    with term.waiting(console):
        return typer.confirm(f"Push {'it' if one else 'them'} in the pull request?", default=False)


def _write_token_exposed(plan: HandoffPlan, allowed: bool) -> str | None:
    """As `contexer issue build` asks it, before anything is spent (GHSA-xxrm-f8cp-6hrj). Only in GitHub Actions."""
    if allowed or os.environ.get("GITHUB_ACTIONS") != "true":
        return None
    token = github_token()
    if plan.repo is None or token is None:
        return None
    with GitHubClient(plan.repo, token) as client:
        return write_token_exposed(client, allowed=False)


def issue_goal(console: Console, plan: HandoffPlan | None, number: int, store: ContractStore) -> tuple[str, str]:
    """The goal an issue describes (its title and text), and a contract id that names the issue."""
    token = github_token()
    if plan is None or plan.repo is None or token is None:
        missing, get_it = (
            ("a GitHub token", "`gh auth login`, or set GITHUB_TOKEN, then run again.")
            if token is None
            else ("a GitHub remote", "`git remote add origin URL` with the repository the issue is in, then run again.")
        )
        _fail(console, f"Cannot read issue #{number}", f"the project needs {missing}", get_it, code=3)
    try:
        with GitHubClient(plan.repo, token) as client:
            found = client.issue(number)
    except GitHubError as exc:
        _fail(
            console,
            f"Cannot read issue #{number}",
            str(exc),
            f"check that the issue is in {plan.repo} and that the token can read it, then run again.",
            code=3,
        )
    if found.get("state") == "closed":
        console.print(f"[yellow]Issue #{number} is closed;[/] working on it anyway.")
    # The same reading as the Actions path: without what GitHub does not show (HTML comments, invisible
    # characters), so nothing reaches an agent that a person looking at the issue could not see.
    goal = shown_issue_goal(found)
    title = visible_text(str(found.get("title") or ""))
    console.print(f"[dim]Issue #{number} · {escape(title)} · {escape(str(found.get('html_url', '')))}[/]")
    return goal, store.unique_id(f"issue {number} {title}")


def _draft(
    console: Console,
    project: Path,
    store: ContractStore,
    goal: str,
    url: str | None,
    drafting: Any = None,
    contract_id: str | None = None,
    origin: str = "",
    read: list[Grounding] | None = None,
    signed_out: bool = False,
) -> tuple[Contract, RunResult | None, GoalAnalyzer]:
    """Draft the checks the 0.4 way. ``read``, when given, is filled with what of the app the draft was grounded on.

    Raises ``SignInFailed`` when the app runs and ``[auth]`` does not sign in: the caller says it in its own form.
    """
    analyzer = GoalAnalyzer(llm_provider=drafting)

    async def compile_contract(on_step: Callable[[str], None]) -> tuple[Contract, RunResult | None]:
        run_dir = RunDir.create(project)
        session = VerificationSession(project, run_dir)
        cid = contract_id or store.unique_id(goal)
        first, pages, asks = draft_steps(analyzer, session)
        try:
            with open_app(project, url, on_status=on_step) as app:
                on_step(first)
                await session.observe_to_draft(app, origin=origin)
                on_step(pages)
                grounding = await read_goal_pages(session, app, goal)
                if grounding.sign_in is not None and not signed_out:
                    raise SignInNeeded(grounding.sign_in)
                if read is not None:
                    read.append(grounding)
                on_step(asks)
                drafted = await session.compile(goal, analyzer, cid, app.repo_context, origin, ui_snapshot=grounding.ui_snapshot)
                return await try_draft(session, app, analyzer, drafted, grounding.ui_snapshot, origin, on_step)
        except AppStartError as exc:
            # nothing runs yet: the checks define the contract
            say_no_app(console, project, exc)
            on_step(asks)
            drafted = from_origin(await session.compile(goal, analyzer, cid, origin=origin), origin)
            if why_not_tried(drafted):
                return drafted, None
            why = str(exc).partition("\n")[0]
            not_started = GateDecision(outcome="error", reasons=[f"the app did not start ({why})"])
            return drafted, session.result(None, [], not_started, require_approval=False)

    with term.working(console, "Starting the app" if url is None else "Opening the app") as step:
        contract, preview = asyncio.run(compile_contract(step))
    if not contract.nothing_tests_the_goal():  # such a draft is not written here: the caller says why, in its own form
        store.save(contract)
    return contract, preview, analyzer


def _approve(
    console: Console,
    store: ContractStore,
    contract: Contract,
    yes: bool,
    preview: RunResult | None = None,
    analyzer: GoalAnalyzer | None = None,
    grounding: Grounding | None = None,
    *,
    anyway: bool = False,
) -> Contract:
    unseen = grounding is not None and not grounding.pages  # drafted just now, and no page of the app was read
    held = grounding is not None and grounding.held  # drafted just now, from another page than the goal is about
    seen = (grounding.ui_snapshot if grounding is not None else "") or None
    if grounding is not None:  # None: these checks were not drafted just now
        print_drafted_from(console, grounding.pages, grounding.warning)
    print_checklist(console, contract, seen=seen)
    print_draft_preview(console, preview, analyzer.redraft_line if analyzer else "", why_not_tried(contract) if grounding is not None else "")
    if analyzer is not None:
        print_drafted_by(console, analyzer)
    warn_if_weak_draft(console, contract, analyzer.last_error if analyzer else None, store.project_dir)
    if yes and contract.source == "rules":
        # Building against a rule-based fallback wastes the agent's budget on a contract nobody chose.
        _fail(
            console,
            "Not approved",
            "--yes never approves a weak draft, and these checks came from fixed rules, not from a model",
            f"add a check for the goal to {store.path_for(contract.id)}, then `contexer contract approve {contract.id}`.",
            code=2,
        )
    if grounding is not None and held and (yes or not is_interactive()):
        store.save(contract)
        _fail(console, "Not approved", *_from_another_page(contract.id, grounding.warning), code=2)
    console.print()
    flagged = in_short(contract, seen)
    say_flagged(console, flagged)
    store.save(contract)
    if yes and flagged.cannot_pass and not anyway:  # before a coding agent is paid for what cannot pass (#317)
        _fail(console, "Not approved", *no_app_passes(store, contract.id, flagged.cannot_pass), code=2)
    if not yes and console.quiet:
        _fail(console, "Not approved", *_not_shown(contract.id), code=2)
    if not yes and not is_interactive():
        _fail(console, "Not approved", *_not_at_a_terminal(contract.id), code=2)
    with term.waiting(console) if not yes else nullcontext():
        while not yes:
            # No Intent agent in this path, so a sentence cannot redraft the checks: the keys are y, n and e.
            kind, _ = _ask_approval(console, can_correct=False, checks=flagged_lines(contract, seen))
            if kind == "approve" and unseen and not approve_unseen(console):
                kind = "reject"
            if kind == "approve" and held and not approve_unseen(console, ELSEWHERE_QUESTION):
                kind = "reject"
            if kind == "approve":
                break
            if kind == "reject":
                _fail(
                    console,
                    "Not approved",
                    "you answered no, so nothing was built",
                    f"edit {store.path_for(contract.id)}, then `contexer run --contract {contract.id}`.",
                    code=2,
                )
            edited = _edit_contract(console, store, contract.id)
            if edited is not None:
                contract = edited
                print_checklist(console, contract, seen=seen)
                console.print()
                say_flagged(console, in_short(contract, seen))
    return record_approval(console, store, contract, by=(AUTOMATIC_APPROVAL_UNSEEN if unseen else AUTOMATIC_APPROVAL) if yes else None)


def record_approval(console: Console, store: ContractStore, contract: Contract, *, by: str | None = None) -> Contract:
    """Write down that ``contract`` was approved, by the person at the terminal when ``by`` is None, and say so."""
    refuse_a_bad_look(console, contract, store.path_for(contract.id))
    refuse_what_tests_no_goal(console, contract, store)
    if not approved_in_last_commit(store.project_dir, contract.id):  # approved, and not built yet (#319)
        note_approval(store.project_dir, contract, IntentStore(store.project_dir).digest(contract.goal))
    approved = store.approve(contract.id, by=by)
    console.print(f"{term.mark('pass')} Approved [bold]{escape(approved.id)}[/]")
    for line in drop_replaced(store, approved):
        term.note(console, "info", escape(line))
    return approved


def check_free_quota(
    console: Console, drafting: Any, agent: CodingAgentAdapter, yes: bool, *, crew: Any = None, needed: int = 0
) -> None:
    """Say before the run, not halfway through it, when OpenRouter's free requests are about to run out.

    ``crew`` is the model of Contexer's own agents and ``needed`` the most model calls they can make
    in this run (the estimate's ceiling). Fewer requests left than that is said, not asked about:
    a run that passes early uses a small part of the ceiling.
    """
    from contexer.llm.chat import uses_free_requests

    users = []
    crew_is_free = uses_free_requests(crew)
    if crew_is_free:
        users.append("Contexer's own agents")
    if (
        drafting is not None
        and getattr(drafting, "provider_name", "") == "openrouter"
        and discovery.is_free_model(drafting.model)
    ):
        users.append("drafting")
    if getattr(agent, "provider", "") == "openrouter" and discovery.is_free_model(getattr(agent, "model_id", "")):
        users.append("the coding agent")
    key = os.environ.get("OPENROUTER_API_KEY")
    if not users or not key:
        return
    quota = discovery.openrouter_free_quota(key)
    crew_calls = needed if crew_is_free else 0
    if quota is None or quota.remaining >= max(discovery.LOW_FREE_REQUESTS, crew_calls):
        return
    size = (
        f"Contexer's own agents can make up to {crew_calls} model calls in this run"
        if crew_calls
        else "a small change took about 15 in our runs, a larger one can take 40 or more"
    )
    detail = (
        f"OpenRouter's free models allow {quota.limit} requests a day and {quota.remaining} are left today "
        f"(the count resets at 00:00 UTC). This run uses them for {' and '.join(users)}; {size}."
    )
    remedy = (
        "Buying $10 of OpenRouter credit raises the limit to 1,000 a day, or `contexer setup` picks another provider."
    )
    console.print()
    if quota.remaining <= 0:
        _fail(console, "No free requests left today", detail, remedy, code=3)
    low = quota.remaining < discovery.LOW_FREE_REQUESTS
    term.note(console, "warn", "[bold yellow]Few free requests left[/]" if low else "[yellow]This run can use more free requests than are left[/]")
    console.print(f"  {escape(detail)}\n  If they run out, the run stops and keeps its best attempt. {escape(remedy)}")
    if low and not yes and not typer.confirm("Start anyway?", default=False):
        _fail(console, "Not started", "you answered no with few free requests left", remedy, code=2)



def _listed(numbers: list[int]) -> str:
    """``2``, ``2 and 3``, ``2, 3 and 4``."""
    shown = [str(n) for n in numbers]
    return shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])} and {shown[-1]}"


def attempts_line(outcome: RunOutcome) -> str:
    """How many attempts, which one is kept, and which repairs changed no file: ``3 · attempt 3 kept · attempts 2 and 3 changed no file, so the change is attempt 1's``.

    Seen on a real app (REL-20): "Attempts 3, attempt 3 kept", where attempts 2 and 3 changed nothing and an
    earlier check had gone away by itself. The attempt whose files are kept is the one that made them.
    """
    line = str(len(outcome.attempts))
    hung = sum(1 for a in outcome.attempts if a.hung)
    if hung:
        line += f" ({hung} of them stopped in a command before a file changed)"
    best = outcome.best_attempt
    if best:
        line += f" · attempt {best} kept"
    unchanged = [a.n for a in outcome.attempts if a.n > 1 and not (a.changed_files or a.outside_changes or a.hung)]
    if not unchanged:
        return line
    line += f" · attempt{'s' if len(unchanged) > 1 else ''} {_listed(unchanged)} changed no file"
    by_n = {a.n: a for a in outcome.attempts}
    made = by_n.get(best) if best else None
    while made is not None and made.n > 1 and not made.changed_files:
        before = by_n.get(made.n - 1)  # the turn began from its files, or from those they were put back to
        made = by_n.get(before.reverted_to) if before is not None and before.reverted_to is not None else before
    if made is not None and made.n != best and made.changed_files:
        line += f", so the change is attempt {made.n}'s"
    return line


def _look_rows(outcome: RunOutcome, looks: list[ReviewNote]) -> list[tuple[str, str]]:
    """What the change did to how the pages look (graph/look.py), in at most four lines.

    That nothing is new is said only when every page was measured before and after. Anything less is in the report.
    With the review off there are no notes, and what the first line counts is shown as it was found.
    """
    look = outcome.look
    if not looks and look is not None:
        first = [found for found in look.found if found.to_read]
        looks = [ReviewNote(source="browser", category="look", severity="medium", explanation=one.said, seen=one.seen) for one in first]
    open_ = look is None or look.unclear or look.allowed or look.why or look.partly or (look.why_before and not look.new_app)
    if look is not None and look.pages and not (looks or look.found or open_):
        clear = "nothing broken or generated-looking" if look.new_app else "nothing new"
        dark = ", and in dark mode" if look.dark else ""
        return [("Looks", f"{clear} on {look.pages} page{'' if look.pages == 1 else 's'} at {widths_said(look.widths)}{dark}")]
    listed = sum(1 for found in look.found if not found.asked_for) + look.more if look is not None else 0
    total = max(len(looks), listed)
    shown = looks[: 4 if total <= 4 else 3]
    if not shown:
        return []
    said = [f"[{'yellow' if n.severity == 'medium' else 'dim'}]{escape(n.explanation)}[/] [dim]{escape(n.seen)}[/]" for n in shown]
    if total > len(shown):
        said.append(f"[dim]and {total - len(shown)} more in the report[/]")
    return [("Looks" if index == 0 else " ", line) for index, line in enumerate(said)]


def _what_settles(reading: Narrowed, contract_id: str) -> str:
    """What a person does about a reading no person settled, whether it is what they meant or not."""
    return (
        f"{reading.nobody()} If you meant {'something else' if reading.settled else 'that'}, say so in the goal and run it again; if not, "
        f"`contexer contract approve {contract_id}` settles it."
    )


def _assumed_rows(assumed: list[str]) -> list[tuple[str, str]]:
    """What the draft took without asking. A choice between two readings is written out: only a person sees that it leaves something out."""
    named, others = between_two(assumed)
    rows = [f"{escape(line)} [dim](a model's words, taken without asking)[/]" for line in named]
    if others:
        count = f"{others} smaller choice{'' if others == 1 else 's'}"
        rows.append(f"[dim]{f'and {count} more' if named else f'{count} the goal does not settle'}, listed in the report[/]")
    return [("Assumed" if index == 0 else " ", row) for index, row in enumerate(rows)]


_CASE_CHARS = MAX_CASE_CHARS + 20  # the whole of it: a mask may be longer than what it hides


def _review_rows(outcome: RunOutcome) -> list[tuple[str, str]]:
    """What reading the diff found: the notes themselves, the ones that need a person first."""
    order = {"high": 0, "medium": 1, "low": 2}
    rows: list[tuple[str, str]] = []
    of_diff = [note for note in outcome.review if note.source != "browser"]  # how the pages look has rows of its own
    for index, note in enumerate(sorted(of_diff, key=lambda n: order.get(n.severity, 3))[:4]):
        where = f"{note.file}:{note.line}" if note.file and note.line else note.file
        style = "red" if note.severity == "high" else "yellow" if note.severity == "medium" else "dim"
        # A model's sentence is one line here and marked as its own, whatever a program did with it: all of it is in the report.
        said = f"{A_MODELS}: {one_line(masked_first(note.explanation))}" if note.source == "reviewer" else note.explanation
        seen = f" [dim]{escape(one_line(note.seen))}[/]" if note.category == "look" and note.source == "scan" else ""
        text = f"[{style}]{note.severity}[/] " + (f"{escape(where)} [dim]·[/] " if where else "") + escape(said) + seen
        rows.append(("Review" if index == 0 else " ", text))
        if note.case.strip() and note.severity != "low":  # the note is cut, and this says in one input what goes wrong (#649)
            rows.append((" ", f"[dim]For example: {escape(one_line(masked_first(note.case), _CASE_CHARS))}[/]"))
    if len(of_diff) > 4:
        rows.append((" ", f"[dim]and {len(of_diff) - 4} more in the report[/]"))
    if outcome.note_repair is not None:  # what became of the turn a model's notes had a part in (#262)
        rows.append(("Review" if not rows else " ", escape(outcome.note_repair.line)))
        if outcome.note_repair.became == "unchanged" and outcome.note_repair.agent_says:
            rows.append((" ", f"[dim]The coding agent says: {escape(one_line(outcome.note_repair.agent_says))}[/]"))
    return rows


def _render(
    console: Console,
    outcome: RunOutcome,
    handoff: Handoff | None = None,
    handoff_error: str | None = None,
    pr: bool = False,
    next_step: bool = False,
) -> None:
    """The end of a run. ``next_step``: a success that was not handed off says what to do with the change.

    A long reason of a run that did not succeed is shown in short (``ending.py``), and the report is named for the rest.
    """
    style = term.TERMINAL_STYLE.get(outcome.terminal, "yellow")
    mark = "pass" if outcome.terminal == "succeeded" else "fail" if style == "red" else "warn"
    if outcome.terminal == "succeeded" and outcome.caveats:
        # Every check was proven, and the reason goes on to say what was not finished (the project's tests, the
        # coding turn). That is not a green tick: a person who reads only the mark must not read "all is well".
        style, mark = "yellow", "warn"
    title = outcome.terminal.replace("_", " ").capitalize()
    if outcome.first_line:
        # The checks passed, and Contexer's own review says a sentence of the goal is not met: a model's word, the exit
        # code is the checks' (#314). Or they passed for one reading of the goal and nobody was asked which is meant
        # (#371), or something has to be read before merging (#355). The first words are not "Succeeded".
        style, mark, title = "yellow", "warn", outcome.first_line
    # The last two are a line of their own; what was proven comes under it, so that neither is read past.
    alone = not outcome.dispute_line and outcome.passed_line
    report = Path(outcome.run_dir, "report.html")
    # Nothing is left out that cannot be read elsewhere: with no report the reason is printed whole.
    short = shortened(outcome) if report.is_file() else None
    reason = short.said if short is not None else outcome.reason
    console.print()
    console.print(f"{term.mark(mark)} [bold {style}]{escape(title)}[/]" + ("" if alone else f" [dim]·[/] {escape(reason)}"))

    rows: list[tuple[str, str]] = [("Checks", escape(outcome.reason))] if alone else []
    if short is not None:  # the thing to do, and where the rest is, before what the run did
        rows += [*short.rows, ("Report", f"{escape(term.path(report))} [dim](the whole reason, with the evidence)[/]")]
    left_open = zip(outcome.narrowed, left_open_lines(outcome.narrowed, outcome.first_line), strict=True)
    for index, (reading, said) in enumerate(left_open):
        rows.append(("Left open" if index == 0 else " ", escape(said if index else f"{said} {_what_settles(reading, outcome.contract_id)}")))
    for index, reading in enumerate(outcome.approved_readings):  # calm: a person read it beside the checks
        rows.append(("Covers" if index == 0 else " ", escape(reading.without())))
    for index, line in enumerate(outcome.unused_fields):
        rows.append(("On the page" if index == 0 else " ", escape(line)))
    if outcome.flagged_line:
        rows.append(("Flagged", f"[yellow]{escape(outcome.flagged_line)}[/]"))
    review = _review_rows(outcome) + _look_rows(outcome, [note for note in outcome.review if note.source == "browser"])
    if outcome.passed_line and outcome.read_first:
        rows += review  # right under the line that counts them
    if outcome.attempts or outcome.terminal == "succeeded":  # before the first turn nothing was built on them
        rows += _assumed_rows(outcome.assumed)
    # A graph run has already shown each attempt as it happened; the summary does not say it twice.
    listed = [] if outcome.engine == "graph" else outcome.attempts
    if outcome.engine == "graph" and len(outcome.attempts) > 1:
        rows.append(("Attempts", attempts_line(outcome)))
    if outcome.escalated_at is not None:
        first = escape(outcome.agent_model or "the agent's default model")
        rows.append(("Coding model", f"{first}, then {escape(outcome.escalate_model or '')} from attempt {outcome.escalated_at}"))
    for a in listed:
        counts = (
            f"{a.verified} verified · {a.refuted} refuted · {a.unverified} unverified"
            if a.outcome != "error"
            else "the app did not run"
        )
        kept = " [dim](kept)[/]" if a.n == outcome.best_attempt and len(outcome.attempts) > 1 else ""
        fresh = " [dim](fresh session)[/]" if a.fresh_session and a.n > 1 else ""
        note = f" [dim]· {escape(a.note)}[/]" if a.note else ""
        rows.append((f"Attempt {a.n}", f"{a.kind}{fresh} · {counts}{kept}{note}"))
    if handoff is not None:
        if handoff.is_pull_request:
            rows.append(
                ("Draft pull request" if handoff.draft else "Pull request", f"[bold]{escape(handoff.url or '')}[/]")
            )
        elif handoff.url:
            rows.append(("Pull request", f"open it at {escape(handoff.url)}"))
        rows.append(("Branch", f"{escape(handoff.branch)} [dim]({handoff.commit[:8]}, you are on it now)[/]"))
        if handoff.note:
            rows.append(("Note", f"[yellow]{escape(handoff.note.strip())}[/]"))
    elif handoff_error:
        rows.append(("Pull request", f"[red]not opened:[/] {escape(handoff_error)}"))
    elif pr and outcome.terminal not in _NO_HANDOFF:
        outside = ", ".join(outcome.outside_changes[:6])
        why = f"the run changed only what no commit holds: {escape(outside)}" if outside else "the run left no changes"
        rows.append(("Pull request", f"[dim]none: {why}[/]"))
    if not (outcome.passed_line and outcome.read_first):
        rows += review
    # The browser check a model drafted from a note, and what became of it: shown, so a person can judge it (#314).
    for note in outcome.review:
        if note.check is not None:
            rows.append(("Review's check", f"[yellow]{escape(note.check.summary())}[/]"))
            rows += [(" ", f"[dim]{escape(' '.join(line.split()))}[/]") for line in note.check.lines()]
    rows += data_rows(outcome.data_left, outcome.final, f"{reason} {rows}")
    if short is None:
        rows.append(("Report", escape(term.path(report))))
    spend = coding_spend(outcome)
    rows.append(("Took", term.duration(outcome.duration_seconds) + (f" · {spend}" if spend else "")))
    where = phase_words(outcome.phases, outcome.duration_seconds, outcome.limit_waits)
    if where:  # the baseline, the coding turns, the replays and the review, each with its time (#261)
        rows.append(("Time", escape(where)))
        paced = limit_hint(outcome.limit_waits, outcome.check_pace)
        if paced:  # part of that time was waiting for the app's rate limit (#302)
            rows.append((" ", f"[dim]{escape(paced)}[/]"))
    used = coding_tokens(outcome)
    if used:  # every coding turn of the run, by what its tokens are paid as (issue 241)
        rows.append(("Coding agent", escape(used)))
    read = records_read_line(outcome.records_read)
    if read:  # its calls named .contexer/runs or .contexer/shadow.git, refused or not (#301)
        rows.append(("Records", f"[yellow]{escape(read)}[/]"))
    bill = bill_line(outcome)
    if bill:
        rows.append(("Contexer's agents", escape(bill)))
    hint = agent_hint(outcome)
    if hint:
        rows.append(("Next", f"[yellow]{escape(hint)}[/]"))
    elif next_step and handoff is None and not handoff_error and not pr:
        # A success that was not handed off: where the change is, how to see it, what to commit with it.
        for index, step in enumerate(next_steps(outcome)):
            rows.append(("Next" if index == 0 else " ", escape(step)))
    term.fields(console, rows)
