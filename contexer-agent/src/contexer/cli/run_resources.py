"""What a run works with and what it cost: the coding agent, the models of Contexer's agents, the budget.

``contexer run``, ``contexer test`` and the issue flow all choose these the same way, so the choosing is
here and not in any one command. Nothing in this module starts a run.
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from contexer.agents import CodingAgentAdapter
from contexer.agents.lean import Lean
from contexer.cli.usage import turns_words
from contexer.config.project import (
    CREW_AGENTS,
    AgentSettings,
    ProjectConfig,
)
from contexer.config.settings import DEFAULT_OPENROUTER_CODING_MODEL
from contexer.contract.store import CONTEXER_DIR
from contexer.controller import RunOutcome, RunSettings
from contexer.crew.budget import DEFAULT_MAX_TOKENS, Budget
from contexer.crew.estimate import RunEstimate, estimate_run
from contexer.crew.reviewer import test_script_refusal


def crew_model(project: Path, on_refused: Callable[[str], None] | None = None) -> Any:
    """The model for Contexer's own agents (Intent, Triage, Diagnoser), or None when none is configured or usable.

    A model that is configured and cannot call tools is refused, and ``on_refused`` is told why:
    without that the run went on under rules and nothing said the model had been set aside.
    """
    from contexer.cli.test_cli import build_model
    from contexer.llm.base import LLMError
    from contexer.llm.chat import ToolCallingError

    try:
        return build_model(project)
    except ToolCallingError as exc:
        if on_refused is not None:
            on_refused(str(exc))
        return None
    except (LLMError, ValueError):
        return None


def run_budget(config: ProjectConfig, max_usd: float | None = None) -> Budget:
    """The budget of one run: the token limit, the project's rates, and the one budget in dollars (the flag wins)."""
    return Budget(
        max_tokens=config.limits.tokens or DEFAULT_MAX_TOKENS,
        max_cost_usd=config.limits.cost_usd,
        max_total_usd=max_usd if max_usd is not None else config.agents.max_usd,
        input_usd_per_mtok=config.agents.input_usd_per_mtok,
        output_usd_per_mtok=config.agents.output_usd_per_mtok,
        cached_input_usd_per_mtok=config.agents.cached_input_usd_per_mtok,
    )


class AgentSettingError(ValueError):
    """A setting under ``[agents.<name>]`` in contexer.toml that cannot be applied."""


def crew_models(
    project: Path,
    config: ProjectConfig,
    *,
    default_provider: str | None = None,
    agents: tuple[str, ...] = CREW_AGENTS,
) -> dict[str, Any]:
    """A model for each of ``agents`` the project names a model or an effort for; the others use the default.

    An agent with an effort and no model of its own gets the default model built with that effort.
    A model that cannot be built raises :class:`AgentSettingError`. It used to be a warning and
    the default model: a project that asked for a cheap model was then billed for the other one.
    """
    from contexer.cli import test_cli
    from contexer.llm.base import LLMError

    models: dict[str, Any] = {}
    for name in agents:
        chosen = config.agents.for_agent(name)
        effort = config.agents.effort_for(name)
        if not chosen.model and not effort:
            continue
        # With no model named, the default one is chosen as `crew_model` chooses it, not `default_provider`'s own default.
        provider = (chosen.provider or default_provider) if chosen.model else None
        asked: dict[str, Any] = {"effort": effort} if effort else {}  # no effort: the call is the one made before
        try:
            models[name] = test_cli.build_model(project, provider, chosen.model, **asked)
        except (LLMError, ValueError) as exc:
            what = f"names the model '{chosen.model}', which" if chosen.model else f'asks for effort = "{effort}" on the default model, which'
            raise AgentSettingError(f"[agents.{name}] in contexer.toml {what} cannot be used: {exc}") from exc
    return models


def bill_line(outcome: RunOutcome) -> str:
    """What Contexer's own agents used, per agent, and what it cost when that is known. '' when none ran."""
    if not outcome.agents:
        return ""
    parts = [f"{a.agent} {a.tokens_in + a.tokens_out:,} tokens" for a in outcome.agents]
    # An agent that used tokens and has no cost: its model has no known price. It is named, never counted as 0.
    unpriced = [a.agent for a in outcome.agents if a.cost_usd is None and a.tokens_in + a.tokens_out > 0]
    if outcome.crew_cost_usd is None and outcome.crew_on_plan:
        # A Claude Code login is billed by its plan, not per call: rates per token would be advice it cannot act on.
        cost = "cost not reported (a Claude Code login is billed by its plan, not per call)"
    elif outcome.crew_cost_usd is None:
        cost = "cost unknown (no price is known for the model; set input_usd_per_mtok and output_usd_per_mtok under [agents] to see it)"
    else:
        cost = f"${outcome.crew_cost_usd:.2f}" + (" estimated from token counts and prices per token" if outcome.crew_cost_estimated else "")
        if unpriced:
            cost += f" · {', '.join(unpriced)}'s cost is unknown and not in that figure"
    return " · ".join(parts) + f" · {cost}"


def coding_cost(outcome: RunOutcome) -> float | None:
    """What the coding agent cost, or None when a turn reported no cost: the figure is then not known, and it is not 0."""
    return None if any(a.agent.cost_usd is None for a in outcome.attempts) else outcome.cost_usd


def coding_spend(outcome: RunOutcome) -> str:
    """What the coding agent spent, for the summary. A turn that reported no cost is said, never shown as $0.00."""
    silent = sum(1 for a in outcome.attempts if a.agent.cost_usd is None)
    # Claude Code says what a turn would cost at list price; on a Claude plan that is not what is billed.
    spend = "agent spend at list price" if outcome.agent.split(" ")[0] == "claude-code" else "agent spend"
    if not silent:
        return f"${outcome.cost_usd:.2f} {spend}" if outcome.cost_usd else ""
    if silent == len(outcome.attempts):
        return "coding agent cost unknown (no turn reported one)"
    return f"${outcome.cost_usd:.2f} {spend} · {silent} turn{'s' if silent != 1 else ''} with no cost reported"


def coding_tokens(outcome: RunOutcome) -> str:
    """What the coding agent's turns used, by what it is paid as, for the summary; "" when no turn said (cli/usage.py)."""
    return turns_words((a.agent.usage.model_dump() if a.agent.usage is not None else None, a.agent.tokens) for a in outcome.attempts)


def _spending(agent: CodingAgentAdapter, settings: RunSettings, budget: Budget | None, has_model: bool) -> str:
    """What bounds the spending of a run, in one sentence; that nothing does is said too (#263).

    ``has_model``: Contexer's own agents have a model. Without one they spend nothing, and nothing is said of them.
    """
    first = settings.budget_usd
    if budget is not None and budget.max_total_usd is not None and agent.reports_cost:  # refused before the run where it does not
        both = f"one budget of ${budget.max_total_usd:.2f} for the coding agent and Contexer's agents"
        return both + (f", of which the coding agent stops at ${first:.2f}" if first else "")
    own = f"Contexer's own agents stop at ${budget.max_cost_usd:.2f}" if has_model and budget is not None and budget.max_cost_usd else ""
    if not agent.reports_cost:  # Codex and OpenCode
        said = f"no spending limit: {agent.name} does not report what it costs (attempts and time still limit the run)"
    elif first:
        said = f"the coding agent stops at ${first:.2f}"
        own = own or ("Contexer's own agents have no dollar limit" if has_model else "")
    else:
        said = f"no spending limit{' for the coding agent' if own else ''} (set one with --max-usd)"
    return said + (f"; {own}" if own else "")


def _estimate(
    settings: RunSettings,
    budget: Budget | None,
    has_model: bool,
    drafts_checks: bool,
    model: Any = None,
    models: dict[str, Any] | None = None,
    project: Path | None = None,
) -> RunEstimate:
    """The ceiling for this run. Each agent's share is priced as its calls will be: on the model it runs on.

    No Prover and no Referee are counted for a ``project`` whose test script cannot prove a note: the review
    asks neither there (crew/reviewer.py: ``test_script_refusal``).
    """

    def price(agent: str, tokens_in: int, tokens_out: int) -> float | None:
        return budget.price(tokens_in, tokens_out, (models or {}).get(agent) or model) if budget is not None else None

    return estimate_run(
        rounds=settings.max_repair_rounds,
        has_model=has_model,
        drafts_checks=drafts_checks,
        review=settings.review,
        prove=settings.prove_notes and (project is None or not test_script_refusal(project)),
        check_notes=settings.prove_notes,  # the Checker needs no test script: it drafts a browser check
        plan=settings.plan,
        planner_steps=settings.agent_steps.get("planner", 12),
        diagnoser_steps=settings.agent_steps.get("diagnoser", 15),
        reviewer_steps=settings.agent_steps.get("reviewer", 12),
        price=price,
    )


class AttemptsRefused(ValueError):
    """The limit of a run was given twice: why that cannot be followed, and what to pass instead."""

    def __init__(self, why: str, remedy: str) -> None:
        super().__init__(f"{why}. {remedy}")
        self.why, self.remedy = why, remedy


def repair_rounds(project: AgentSettings, *, rounds: int | None, attempts: int | None) -> int:
    """How many repair rounds a run may take: ``--attempts`` or ``--rounds``, then ``[agent]``, then 2.

    An attempt is one turn of the coding agent followed by a replay of the checks. The first builds and each
    later one repairs what the replay found, so N attempts are N - 1 repair rounds and the default of 3
    attempts is the 2 rounds it always was. The run itself counts rounds (``RunSettings.max_repair_rounds``).
    """
    if rounds is not None and attempts is not None:
        raise AttemptsRefused(
            "--attempts and --rounds set the same limit",
            "pass one of them: --attempts counts the first build too, so --attempts 3 is --rounds 2.",
        )
    if attempts is not None:
        return attempts - 1
    return rounds if rounds is not None else project.repair_rounds


def _limits_line(agent: CodingAgentAdapter, settings: RunSettings, budget: Budget | None, has_model: bool) -> str:
    repairs = settings.max_repair_rounds
    limits = (
        f"up to {repairs + 1} attempts (1 build, then up to {repairs} repair{'' if repairs == 1 else 's'})"
        if repairs
        else "1 attempt (the build, no repair)"
    )
    return f"{limits} · {_spending(agent, settings, budget, has_model)}"


def choose_agent(project: AgentSettings, flag_name: str | None, flag_model: str | None) -> tuple[str, str | None]:
    """Coding agent and model: --agent/--model, then [agent] in contexer.toml, then `contexer setup`, then Claude Code."""
    return _choice(project, flag_name, flag_model)[:2]


def _choice(project: AgentSettings, flag_name: str | None, flag_model: str | None) -> tuple[str, str | None, str]:
    """What :func:`choose_agent` chooses, and who named the model, in words ('' when nobody did)."""
    from contexer.config.user import from_user_settings

    set_in_project = project.model_fields_set
    name = (
        flag_name
        or (project.name if "name" in set_in_project else None)
        or os.environ.get("CONTEXER_AGENT")
        or project.name
    )
    model = flag_model or project.model
    named = "named with --model" if flag_model else "named in contexer.toml ([agent] model)" if project.model else ""
    if model is None and name == os.environ.get("CONTEXER_AGENT"):
        model = os.environ.get("CONTEXER_AGENT_MODEL")  # saved together with that agent
        saved = from_user_settings("CONTEXER_AGENT_MODEL")
        named = ("saved by `contexer setup`" if saved else "named by CONTEXER_AGENT_MODEL") if model else ""
    return name, model, named


def agent_chosen_by(project: AgentSettings, flag_name: str | None) -> str:
    """Who chose the coding agent :func:`choose_agent` chooses, in words ('' when nobody did: the default)."""
    from contexer.config.user import from_user_settings

    if flag_name:
        return "chosen with --agent"
    if "name" in project.model_fields_set:
        return "named in contexer.toml ([agent] name)"
    if os.environ.get("CONTEXER_AGENT"):
        return "saved by `contexer setup`" if from_user_settings("CONTEXER_AGENT") else "named by CONTEXER_AGENT"
    return ""


def agent_not_installed(name: str, project: AgentSettings, flag_name: str | None) -> tuple[str, str] | None:
    """Why and what to do when coding agent ``name`` runs a command that is not on the PATH, or is an OpenCode whose
    server Contexer cannot talk to (#385); None when it can be used.

    Asked before anything is drafted or spent (issue 178): the adapter finds out only when its first turn starts.
    """
    from contexer.agents.installed import INSTALL, installed_agents, missing_command, too_new

    command = missing_command(name)
    newer = too_new(name)
    if command is None and newer is None:
        return None
    name = "claude-code" if name == "claude" else name
    chosen_by = agent_chosen_by(project, flag_name)
    who = chosen_by or "a run uses when none is chosen"
    if newer:
        why = f"{name}, the coding agent {who}, is OpenCode {newer}, which Contexer cannot drive yet: it works with OpenCode 1"
        get = f"remove it and install version 1 (`{INSTALL[name]}`)"
    else:
        why = f"{name}, the coding agent {who}, is not installed: there is no `{command}` command on the PATH"
        get = f"install it (`{INSTALL[name]}`)"
    others = [other for other in installed_agents() if other != name]
    instead = (
        "choose one that is installed: " + " or ".join(f"--agent {other}" for other in others)
        if others
        else "install another and choose it with --agent"
    )
    saved = "; `contexer setup --agent NAME` changes the saved one" if chosen_by.startswith("saved") else ""
    return why, f"{get}, or {instead}{saved}."


# OpenCodeAgent.model_source, in words, for a model nobody named on the way to the adapter.
_MODEL_SOURCES = {
    "environment": "named by OPENCODE_MODEL_PROVIDER and OPENCODE_MODEL_ID",
    "contexer": "Contexer's own model, as no coding model is set",
    "openrouter-key": "a free model on your OpenRouter key, as no coding model is set",
}


def model_origin(agent: CodingAgentAdapter, project: AgentSettings, flag_name: str | None, flag_model: str | None) -> str:
    """Where the coding agent's model came from, for the run's header and `contexer doctor`.

    Only an agent that says how its model was chosen has an answer (OpenCode: ``agents/opencode_model.py``);
    for the others it is ''. A run once used a model nobody had chosen, and nothing said why.
    """
    source = getattr(agent, "model_source", "")
    if source == "named":
        return _choice(project, flag_name, flag_model)[2] or "named for this run"
    return _MODEL_SOURCES.get(source, "")


def lean_turn(
    agent: CodingAgentAdapter,
    escalation: CodingAgentAdapter | None,
    project_dir: Path,
    project: AgentSettings,
    flag: bool | None,
    *,
    resuming: bool = False,
    started: Lean | None = None,
) -> Lean | None:
    """Make the run's coding turns lean when it is asked for, and say what was turned off; None when it is not.

    ``--lean`` or ``--no-lean`` (``flag``), then ``[agent] lean``, then off. Decided here, once, before the
    first turn: the set must not change inside a session, or the provider's cache is lost (issue 241). So a
    resumed run (``resuming``) is not asked again: it gets what it was ``started`` with, and nothing when it
    was started without. The second coding model gets the first one's set.
    """
    if resuming:
        if started is None:
            return None
        lean = agent.go_lean(project_dir, started.kept_mcp_servers, same_as=started)
    elif not (project.lean if flag is None else flag):
        return None
    else:
        lean = agent.go_lean(project_dir, project.keep_mcp)
    if escalation is not None:
        escalation.go_lean(project_dir, lean.kept_mcp_servers, same_as=lean)
    return lean


def lean_row(lean: Lean | None) -> str:
    """What a lean run turned off, as Rich markup for a header's ``Lean`` row; '' for a run that is not lean.

    Names of tools and MCP servers only. A server's name is the person's own text, so it is shown inert.
    """
    from contexer.cli.term import escape

    if lean is None:
        return ""
    return escape(lean.describe() if lean.nothing else f"off for this run: {lean.describe()}")


def agent_line(agent: CodingAgentAdapter, origin: str) -> str:
    """The coding agent with its model and where that came from, as Rich markup for a header's ``Agent`` row."""
    from contexer.cli.term import escape

    return escape(agent.describe()) + (f" [dim]· {escape(origin)}[/]" if origin else "")


_GOAL_IN_REASON = re.compile(r'Not checked: "[^\n]*?" \(|«[^»]*»')
_RATE_LIMITED = ("rate limit", "too many requests", "429")


_ACCOUNT_PROBLEMS = (
    "credit balance",
    "credits",
    "unauthorized",
    "401",
    "authentication",
    "api key",
    "not logged in",
    "login",
)


class EscalationRefused(ValueError):
    """``[agent] escalate_model`` cannot do what it says in this run: why, and what to change."""

    def __init__(self, why: str, remedy: str) -> None:
        super().__init__(f"{why}. {remedy}")
        self.why, self.remedy = why, remedy


DEFAULT_ESCALATE_AFTER = 2


def escalate_after_for(project: AgentSettings, rounds: int) -> int:
    """How many repairs in a row may not help before a run of ``rounds`` repair rounds switches models.

    The one place the number is worked out, for ``contexer run``, the issue build and ``contexer doctor``.
    Unset, it is 2, lowered so that the last round is the second model's: with the default two rounds the
    first model gets one repair. A number that was written is kept as written, and refused when it leaves
    the second model no turn; so is a run with fewer than two rounds, where no number can.
    """
    if not project.escalate_model:
        return project.escalate_after or DEFAULT_ESCALATE_AFTER  # nothing switches; the number is never read
    raise_rounds = "raise the rounds to at least {} (--rounds, or [agent] max_repair_rounds)."
    if rounds < 2:
        raise EscalationRefused(
            f"[agent] escalate_model would never get a turn: the first model has the first attempt and at least one "
            f"repair, and the run has {rounds} repair round{'' if rounds == 1 else 's'}",
            raise_rounds.format(2),
        )
    after = project.escalate_after
    if after is None:
        return min(DEFAULT_ESCALATE_AFTER, rounds - 1)
    if after >= rounds:
        raise EscalationRefused(
            f"[agent] escalate_model would never get a turn: the switch comes after {after} repair "
            f"round{'' if after == 1 else 's'} that did not help, and the run has {rounds}",
            f"set escalate_after below {rounds}, or " + raise_rounds.format(after + 1),
        )
    return after


def escalation_agent(project: AgentSettings, name: str, first: CodingAgentAdapter, *, rounds: int) -> CodingAgentAdapter | None:
    """The same coding agent on ``[agent] escalate_model``, or None when the project sets no second model.

    A setting that would do nothing is refused before anything is spent, never run without a word: an
    agent whose model Contexer does not choose, a second model that is the first, and a switch that the
    round limit leaves no turn for (the switch adds no round).
    """
    second = project.escalate_model
    if not second:
        return None
    if not first.sets_model:
        raise EscalationRefused(
            f"[agent] escalate_model is set, but Contexer does not choose the model of the {first.name} agent, so it cannot switch it",
            "remove escalate_model from contexer.toml, or use claude-code, codex or opencode.",
        )
    from contexer.agents import create_agent

    stronger = create_agent(name, second)
    if stronger.model == first.model:
        raise EscalationRefused(
            f"[agent] escalate_model is '{second}', the same model the run starts on",
            "name a stronger model in contexer.toml, or remove escalate_model.",
        )
    escalate_after_for(project, rounds)  # refuses a pair that leaves the second model no turn
    return stronger


def agent_hint(outcome: RunOutcome) -> str | None:
    """What to do when the coding agent itself could not run (no credit, not logged in)."""
    # The reason may quote the goal ("Not checked: ...", «...»): its words are not what the provider said (#327).
    said = _GOAL_IN_REASON.sub(" ", outcome.reason)
    reason = " ".join([said, *(a.agent.error or "" for a in outcome.attempts)]).lower()
    again = f"`contexer run --contract {outcome.contract_id}`"
    if "free-models-per-day" in reason:
        return (
            "OpenRouter's daily free-model requests ran out (the count resets at 00:00 UTC). Run "
            f"{again} then, buy $10 of credit for 1,000 a day, or `contexer setup` another provider."
        )
    if any(limit in reason for limit in _RATE_LIMITED):
        return f"the model's provider is rate-limiting requests. Wait a minute, then {again} continues from the approved checks."
    if outcome.terminal != "agent_error":
        return None
    if not any(problem in reason for problem in _ACCOUNT_PROBLEMS):
        return None
    # The model is named: without one OpenCode builds on Contexer's own provider, which may be the account that just failed.
    free = f"--agent opencode --model openrouter/{DEFAULT_OPENROUTER_CODING_MODEL}"
    if os.environ.get("OPENROUTER_API_KEY") and shutil.which("opencode"):
        return f"the agent's account cannot run it; `{free}` runs it on a free model of your OpenRouter key."
    if os.environ.get("OPENROUTER_API_KEY"):
        return (
            "the agent's account cannot run it. Install OpenCode (npm i -g opencode-ai@1) and use "
            f"`{free}` to run it on a free model of your OpenRouter key."
        )
    return "the agent's account cannot run it: log in to it, add credit, or choose another with --agent."


def next_steps(outcome: RunOutcome) -> list[str]:
    """What to do after a run that succeeded and handed nothing off: two sentences, or none.

    The change is in the working folder and not committed; how to see it; what under ``.contexer/`` to commit
    with it (the contract, the intent, the ``.gitignore`` the run wrote), as git sees it; or ``--pr``.
    """
    if outcome.terminal != "succeeded" or not outcome.changed_files or not outcome.run_dir:
        return []
    project = Path(outcome.run_dir).resolve().parents[2]  # <project>/.contexer/runs/<run>
    # What git would add under .contexer/: its own .gitignore keeps the runs out and lets the contracts through.
    listed = _git_lines(project, "ls-files", "--others", "--modified", "--exclude-standard", "--", CONTEXER_DIR)
    if listed is None:  # not a git repository, or git is not installed
        return [
            f"The change is in the project folder: `contexer runs show {outcome.run_id} --diff` shows it.",
            "Next time, add --pr to have Contexer commit it and open a pull request.",
        ]
    files = sorted(dict.fromkeys(listed))
    shown = ", ".join(files[:4]) + (f" and {len(files) - 4} more" if len(files) > 4 else "")
    commit = f"Commit {shown} with it" if files else "Commit it"
    return [
        "The change is in the working folder and not committed: `git status` and `git diff` show it.",
        f"{commit}, or next time add --pr to have Contexer commit it and open a pull request.",
    ]


def _git_lines(project: Path, *args: str) -> list[str] | None:
    """What a read-only git command prints, a line each; None when it cannot be asked."""
    import subprocess

    try:
        done = subprocess.run(
            ["git", *args], cwd=project, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return [line.strip() for line in done.stdout.splitlines() if line.strip()]
