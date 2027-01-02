"""What a run is configured with and what it reports. Shared by both engines."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from contexer import __version__
from contexer.agents.base import AgentTurn
from contexer.config.project import LookMode
from contexer.contract.kinds import CannotPass, approved_with
from contexer.contract.reading import Narrowed, disputed_line, first_line, passed_line
from contexer.crew.reviewer import DEFAULT_COMMAND_TIMEOUT, CommandRun, ReviewNote
from contexer.crew.triage import TriageDecision
from contexer.evidence.test_report import AgentUsage
from contexer.gate.models import FlakyPolicy, JudgedPolicy, LookSummary, NoteRepair, RunResult

TerminalState = Literal[
    "succeeded",
    "failed_checks",
    "needs_human",
    "budget_exhausted",
    "timed_out",
    "tampered",
    "agent_error",
    "app_error",
    "cancelled",
    # Contexer itself failed. The run still ends in order: files put back, a report, the traceback kept.
    "internal_error",
]

Engine = Literal["classic", "graph"]


class RunSettings(BaseModel):
    max_repair_rounds: int = 2
    budget_usd: float | None = None
    turn_timeout: float = 900.0
    # Seconds a turn may go with nothing from the coding agent before it is ended early
    # ([agent] silence_timeout); 0: only turn_timeout ends a turn.
    silence_timeout: float = 240.0
    # Seconds one command of the coding agent may run when it named no timeout ([agent] call_timeout); 0: not timed.
    call_timeout: float = 600.0
    wall_clock: float = 3600.0
    judged_policy: JudgedPolicy = "advisory"
    # [gate] flaky: "fail" ends a run whose checks all pass, one of them only on a second replay, as failed.
    flaky_policy: FlakyPolicy = "pass"
    replay_others: bool = True
    # Draft the checks for somebody who is not signed in, though the goal's page is behind a sign-in and there is no [auth].
    signed_out: bool = False
    # Read the project before the first coding turn and add a brief to the first instruction (crew/planner.py).
    plan: bool = True
    # Read the diff of a passing attempt before the run ends (crew/reviewer.py).
    review: bool = True
    # Ask a model for a unit test for the review's notes, and run it ([review] prove_notes; crew/proofs.py).
    prove_notes: bool = True
    # Ask the coding agent about a medium or high note only a model stands behind, in the one repair a review may start
    # ([review] repair_notes; crew/model_notes.py).
    repair_notes: bool = True
    # Replay one check that saves a form with its last press as a double click ([review] double_click; graph/double_press.py).
    double_click: bool = True
    # Seconds each of the project's own commands (test, lint, typecheck) may take in that review
    # ([review] command_timeout). One that takes longer is stopped and said: it proves nothing.
    command_timeout: float = DEFAULT_COMMAND_TIMEOUT
    # How the pages look, measured before the first turn and after each attempt ([look] mode; graph/look.py): "off",
    # "report" (said beside the result) or "repair" (one turn for it, undone when a check breaks). Never a verdict.
    # Off here, "repair" in contexer.toml: the commands pass that on, and a caller that sets nothing has nothing measured.
    look: LookMode = "off"
    # Step caps for Contexer's own agents, by name ("diagnoser", "reviewer"); the agent's default when absent.
    agent_steps: dict[str, int] = Field(default_factory=dict)
    # With a second coding agent given to the run: how many repair rounds in a row may fail to raise the
    # best score before the run switches to it ([agent] escalate_after).
    escalate_after: int = 2
    # The servers outside this computer the app uses while the checks run, as sentences for the report (cli/live_server.py).
    live_servers: list[str] = Field(default_factory=list)


class Attempt(BaseModel):
    n: int
    kind: Literal["implement", "repair"]
    fresh_session: bool
    # The model the coding agent was told to use for this attempt. None: its own default, or an older run.json.
    model: str | None = None
    # Seconds between the end of the session's turn before this one and the start of this one. None: the turn
    # started a session, or an older run.json. Beside `agent.first_call.cache_read` it says how long the
    # provider's cache lasted (issue 241, step 5).
    idle_seconds: float | None = None
    agent: AgentTurn
    snapshot: str
    changed_files: list[str] = Field(default_factory=list)
    # What this attempt's turn changed that no snapshot holds, by name (checkpoint/outside.py). The run's list is on RunOutcome.
    outside_changes: list[str] = Field(default_factory=list)
    # The [[app.services]] that outlived their command and ran as they were before the restart for this attempt, by name.
    kept_services: list[str] = Field(default_factory=list)
    outcome: str
    verified: int = 0
    refuted: int = 0
    unverified: int = 0
    score: int
    signatures: list[str] = Field(default_factory=list)
    reverted_to: int | None = None
    note: str = ""
    result_dir: str = ""
    # The turn was stopped in a command that did not end, before it changed a file (#324): nothing was built and
    # nothing was checked, so it is no repair round and is compared with no other attempt (#434).
    hung: bool = False
    # Contexer's own [auth] sign-in failed after this attempt, so no check ran (#286). A repair turn that
    # follows was sent for that, and what it changed is named in the review.
    could_not_sign_in: bool = False


class RunOutcome(BaseModel):
    run_id: str
    contract_id: str
    agent: str
    # The model the coding agent was told to use ([agent] model, --model, CONTEXER_AGENT_MODEL). None: its own
    # default, which Contexer does not know; also in a run.json written before this was recorded.
    agent_model: str | None = None
    # The stronger model the run could switch to ([agent] escalate_model), and the first attempt built with
    # it. `escalated_at` is None when the run never switched; both are None when no second model was set.
    escalate_model: str | None = None
    escalated_at: int | None = None
    terminal: TerminalState
    reason: str = ""
    attempts: list[Attempt] = Field(default_factory=list)
    best_attempt: int | None = None
    final: RunResult | None = None
    cost_usd: float = 0.0
    duration_seconds: float = 0.0
    started_at: str = ""
    diff: str = ""
    changed_files: list[str] = Field(default_factory=list)  # project-relative, baseline → what was left
    # Those of them that the first snapshot did not hold: the run made them. A changed file that is not here was
    # in the project before the run, in git or not (the hand-over asks before it publishes one that was not, #305).
    created_files: list[str] = Field(default_factory=list)
    run_dir: str = ""
    contexer_version: str = __version__
    # Which loop drove the run. "classic" is what a run.json written before 0.5.0 holds (and what one without
    # the field means); every run since is "graph". The fields below are the graph's.
    engine: Engine = "classic"
    triage: list[TriageDecision] = Field(default_factory=list)
    agents: list[AgentUsage] = Field(default_factory=list)  # Contexer's own agents: Intent, Triage, Diagnoser
    intent_id: str = ""
    corrections: list[str] = Field(default_factory=list)
    # What the review of the final state found. Advice and facts about the diff; never part of the verdict.
    review: list[ReviewNote] = Field(default_factory=list)
    # The repair turn that notes only a model stands behind had a part in, and what became of it (#262). None: there was none.
    note_repair: NoteRepair | None = None
    # The project's own commands as that review ran them: each with how it ended, its seconds and its time limit.
    commands: list[CommandRun] = Field(default_factory=list)
    # The same commands as they ended on the project as it was found, before the first turn (#281). One that
    # failed then is not the change's to fix. Empty: the review was off, the project has none, or an older run.json.
    commands_before: list[CommandRun] = Field(default_factory=list)
    # What a run that succeeded does not know, in plain sentences that are also the end of `reason`: a project
    # command that did not finish or could not be run, a coding turn that was stopped at its time limit.
    # Every check was still proven; these say what was not. A run that proved its goal and is left to a person
    # for an earlier check (#370) has them too.
    caveats: list[str] = Field(default_factory=list)
    # How many checks of the run may have saved something in the app's data, where nothing puts it back
    # (verification/left_data.py). Only `_render` says it: it is about the person's data, and no caveat of the change (#537).
    data_left: int = 0
    # The sentence of the goal the review of a run that succeeded disputes (crew/reviewer.py: disputing_note); ''
    # when none. A model's word: `terminal` and the exit code are the checks', and unchanged by it (#314).
    disputed: str = ""
    # Files the app can load that no snapshot holds (node_modules packages, env files, local databases) and that
    # changed during a coding turn (checkpoint/outside.py). The checks may rest on them, and the pull request
    # leaves them out: the reason says so, and the pull request is a draft.
    outside_changes: list[str] = Field(default_factory=list)
    # What Contexer's own agents cost in this run. None: the provider reports no price and no rates are configured.
    crew_cost_usd: float | None = None
    # True when any of it was worked out from tokens and the configured rates.
    crew_cost_estimated: bool = False
    # True when Contexer's own agents ran on a Claude Code login, which is billed by its plan and not per call.
    crew_on_plan: bool = False
    # The hash of the checks as they were last approved in this run. The hand-off commits no contract that differs.
    approved_hash: str = ""
    # Sentences the goal states in quotes that no approved check expects (contract/coverage.py). A run that
    # ends "every check proven" with any of these has not proven the whole goal, and its reason says so.
    unchecked: list[str] = Field(default_factory=list)
    # What code flagged in the checks as they were approved (contract/lint.py: approval_flags): "[check id] flag"
    # for one check, "across these checks, ..." for all of them. A flag never refuses a person's approval: a later
    # reader sees here that the run was built against, say, two checks that cannot both pass (#312). `--yes` stops
    # on those no correct app can pass, unless `--approve-anyway` was given; they are `approved_cannot_pass` (#317).
    # Empty: nothing was flagged, or an older run.json.
    approved_flags: list[str] = Field(default_factory=list)
    approved_cannot_pass: list[CannotPass] = Field(default_factory=list)
    # Parts of the goal that were never checks, because nothing in the app shows them (contract/coverage.py:
    # hollow_checks). The reason of a run that ends "every check proven" says that these are not among them.
    unobservable: list[str] = Field(default_factory=list)
    # Where the checks are for the smaller of two readings of the goal and nobody was asked which is meant
    # (contract/store.py: open_readings): a run that succeeded says it in its first line, `passed_line`, and its
    # pull request is a draft. `approved_readings` are the ones a person chose or approved with the checks, said
    # calmly. `assumed` are the other choices of the draft. Empty: there was none, or an older run.json.
    narrowed: list[Narrowed] = Field(default_factory=list)
    approved_readings: list[Narrowed] = Field(default_factory=list)
    assumed: list[str] = Field(default_factory=list)
    # The fields of a form on the page that no check changes, one sentence for a form (contract/unused.py, #409). A note.
    unused_fields: list[str] = Field(default_factory=list)
    # What a person has to read before merging a run that succeeded, one short line each, facts first
    # (crew/to_read.py: to_read). It is in `passed_line` too, and changes no verdict and no exit code.
    read_first: list[str] = Field(default_factory=list)
    # The earlier contracts replayed before the first turn: whether that ran, and the checks ("contract/check")
    # that passed and failed then. None: there was no earlier contract, so nothing was replayed.
    baseline: dict[str, Any] | None = None
    # In the state the run left: earlier checks that were already failing before it (they did not count and are
    # not proven), and earlier checks it broke -> the attempt that broke each.
    stale: list[str] = Field(default_factory=list)
    regressions: dict[str, int] = Field(default_factory=dict)
    # Earlier checks that fail in that state and could not be judged: the replay before the first turn did not
    # run (`baseline["why"]`), so nothing says whether they passed before; or they passed then and fail now on the
    # code as it was found too (#370; `reason` says which). Not counted, not repaired, not proven.
    not_judged: list[str] = Field(default_factory=list)
    # For the next run: each check of the second kind -> the run that could not judge it, this one or an earlier one.
    # One of an earlier run is here when it passes now too (graph/facts.py: left_unjudged); `stale` has those that fail.
    not_judged_since: dict[str, str] = Field(default_factory=dict)
    # Seconds of the run spent in each phase of the work: "baseline" (the earlier contracts, before the first
    # turn), "turns" (the coding agent), "replays" (the checks, in a browser) and "review". A phase that did
    # not happen is absent; what is left of `duration_seconds` is everything else. Empty in an older run.json.
    phases: dict[str, float] = Field(default_factory=dict)
    # Seconds of a phase ("baseline", "replays") the checks spent waiting for the app's rate limit: the wait a
    # 429 asked for, a check held for one, the pause learned from one (#302). Empty: no replay met a limit.
    # `check_pace` is that learned pause between checks, in seconds; 0 when none was learned.
    limit_waits: dict[str, float] = Field(default_factory=dict)
    check_pace: float = 0.0
    # Checks a rule doubted during the run, by their steps alone (graph/doubt.py): "contract/check" -> the fact.
    # No coding turn was spent on one, and none was passed or dropped for it. Empty: none, or an older run.json.
    doubted_checks: dict[str, str] = Field(default_factory=dict)
    # How the pages looked before the first turn and in the state the run left (graph/look.py). It is said, and
    # changes neither `terminal` nor the exit code. None: `[look] mode` was off, the run was stopped, or an older run.json.
    look: LookSummary | None = None

    @property
    def dispute_line(self) -> str:
        """``Checks passed; the review disputes: «the sentence»`` for a run that succeeded and is disputed; '' otherwise."""
        return disputed_line(self.disputed) if self.terminal == "succeeded" else ""

    @property
    def passed_line(self) -> str:
        """For which reading of the goal a run that succeeded did, and what a person has to read first; '' when there is neither."""
        return passed_line(self.narrowed, self.read_first) if self.terminal == "succeeded" else ""

    @property
    def first_line(self) -> str:
        """What stands in place of "Succeeded", one of the two above; '' when the run says "Succeeded" or did not."""
        return first_line(self.narrowed, self.read_first, self.disputed) if self.terminal == "succeeded" else ""

    @property
    def flagged_line(self) -> str:
        """The flagged checks a run that did not succeed was approved with and did not prove, by name; '' for a run that did, and for none (#317)."""
        if self.terminal == "succeeded":
            return ""
        rows = [r for one in (self.final.contracts if self.final is not None else []) if one.verification is not None for r in one.verification.criteria_results]
        return approved_with(self.approved_flags, self.approved_cannot_pass, {r.criterion_id for r in rows if r.proven and r.verdict == "verified"})

    @property
    def records_read(self) -> int:
        """The coding agent's tool calls, over every attempt, that named a path under Contexer's own records (#301)."""
        return sum(a.agent.records_read for a in self.attempts)

    @property
    def exit_code(self) -> int:
        return {
            "succeeded": 0,
            "failed_checks": 1,
            "needs_human": 2,
            "tampered": 2,
            "budget_exhausted": 2,
            "timed_out": 2,
            "agent_error": 3,
            "app_error": 3,
            "cancelled": 130,  # the shell's code for Ctrl+C
            "internal_error": 3,
        }[self.terminal]
