"""What a run needs that cannot be written to a checkpoint.

The browser, the dev server, the coding agent, the snapshot repository and
the models are live objects. They belong to the process, so a resumed run
builds them again; the state (``state.py``) is what survives.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from langchain_core.language_models.chat_models import BaseChatModel

from contexer.addresses import credential_values, local_databases_in
from contexer.agents.base import CodingAgentAdapter
from contexer.appserver import RunningApp
from contexer.appserver.services import StartedServices
from contexer.browser.tools import sign_in_secrets
from contexer.checkpoint import ShadowRepo
from contexer.checkpoint.kept import KeptSecrets
from contexer.config.project import (
    CONFIG_FILE,
    ProjectConfig,
    ProjectConfigError,
    load_project_config,
    parse_project_config,
)
from contexer.contract import Contract, ContractStore
from contexer.contract.reading import smaller_choices
from contexer.contract.runrecord import keep_guard
from contexer.contract.store import approved_automatically
from contexer.controller.models import RunOutcome, RunSettings
from contexer.controller.prompts import masked_for_agent
from contexer.controller.shared import ContractGuard
from contexer.crew.budget import Budget
from contexer.crew.context_sources import ContextSource, instruction_sources, intent_source, issue_source, sources_read
from contexer.crew.reviewer import CommandRun, ProjectCommand
from contexer.crew.transcript import environment_secrets
from contexer.evidence.rundir import RunDir, write_whole
from contexer.gate.models import RunResult
from contexer.github import issues as github_issues
from contexer.intent.store import IntentError, IntentSpec, IntentStore
from contexer.look.marks import Mark
from contexer.look.models import Finding, Looks
from contexer.verification.runner import CheckRunner
from contexer.workflow.inspector import RepositoryContext

EventFn = Callable[[str, str], None]


@dataclass(frozen=True)
class RunEvent:
    """One thing that happened in a run, with the data a watcher needs to draw it.

    ``kind`` and ``message`` are what the words-only stream (``EventFn``) carries. ``data`` is plain
    values only. Kinds that have no words (``checks``, ``attempt-start``, ``end``) are sent here alone.
    """

    kind: str
    message: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    # Seconds since the run began.
    at: float = 0.0
    # What an app that did not start had printed itself, for a terminal to show the end of it (``cli/lastwords.py`` masks it
    # for that). In no JSON: the run folder has it.
    log: str = ""

    def as_json(self) -> dict[str, Any]:
        """The event as one flat object: ``event``, ``at``, ``message`` when there is one, then its data."""
        flat: dict[str, Any] = {"event": self.kind, "at": round(self.at, 2)}
        if self.message:
            flat["message"] = self.message
        flat.update(self.data)
        return flat


DetailFn = Callable[[RunEvent], None]
# A question for the person: an approval, or what to do next. Returns their answer.
AskFn = Callable[[dict[str, Any]], dict[str, Any]]
_RESULT_FILE = "run-result.json"
# Written when a run is stopped in order: the snapshot of the work that was unfinished at that moment.
# A resume reads it once and removes it, so a later hard kill is never mistaken for an orderly stop.
STOPPED_FILE = "stopped.ref"
# Written while a coding turn is under way, as soon as the agent has a session: the attempt, the agent and
# the session's id. The checkpoint holds none of it until the turn returns (graph/cut_off.py).
TURN_FILE = "turn.json"
# In a run's folder only while the project holds the code as it was found and not the attempt's (graph/found_code.py): the
# attempt whose files belong there. A process that is killed then leaves it, and `contexer run`, `runs show` and a
# resume read it (graph/resume_point.py: settle_left_asking, asking_line). It stays, and names them under "left", when all are back
# but files that a program had open. "install": whether packages were installed for the question (graph/saved_meanwhile.py).
ASKING_FILE = "asking.json"


@dataclass
class CutOffTurn:
    """A coding turn the run was stopped in, which this resume can continue (``graph/cut_off.py``)."""

    n: int
    session_id: str
    # The snapshot of the files as the turn left them.
    work: str
    # How a person gets those files back: the flag of `contexer restore RUN`.
    kept: str
    # What the resume would have said about the files it put back, held until it is known whether they return.
    put_back: str = ""


def _texts(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, (Mapping, list, tuple)):
        for item in value.values() if isinstance(value, Mapping) else value:
            yield from _texts(item)


@dataclass
class RunContext:
    project: Path
    agent: CodingAgentAdapter
    settings: RunSettings
    run: RunDir
    shadow: ShadowRepo
    store: ContractStore
    intents: IntentStore
    runner: CheckRunner
    on_event: EventFn
    # The same coding agent on a stronger model, for what `agent` could not fix. None: the run has one model.
    escalation: CodingAgentAdapter | None = None
    repo: RepositoryContext | None = None
    # What served in the project as it was found, when its files were served as they are; None when they were not (state.py).
    were_files: list[str] | None = None
    on_detail: DetailFn | None = None
    url: str | None = None
    model: BaseChatModel | None = None
    # A model for one agent by name, where the project chose one; the others use ``model``.
    models: dict[str, BaseChatModel] = field(default_factory=dict)
    budget: Budget | None = None
    can_ask: bool = False
    corrections: Callable[[], str | None] | None = None
    pending_correction: str | None = None
    # Set by a resume into a coding turn that was cut off; the next visit of `coder_turn` takes it.
    cut_off: CutOffTurn | None = None
    # Whether this process has already asked if the [auth] sign-in works (it is asked once, before spending).
    signed_in_checked: bool = False
    # That sign-in worked: the first coding turn writes it to the state (`signed_in_before`).
    signed_in_before: bool = False
    # The browser state it got, for the pages that are looked at before the first turn (graph/look.py): an app may allow
    # few sign-ins. As good as the password: it stays in this process, out of the checkpoint, the run folder and a repr.
    signed_in_state: dict[str, Any] | None = field(default=None, repr=False)
    # Whether this process has already run the [app] reset once to see that it works (before spending, REL-26).
    reset_checked: bool = False
    # The content hash of the contract whose checks were last announced to a view.
    announced: str = ""
    guard: ContractGuard | None = None
    contract: Contract | None = None
    # Set by a resume: a person just said yes to checks that only `--yes` had approved. It becomes their approval
    # when the graph goes on (engine.py: _approve_in_their_name).
    now_theirs: bool = False
    # The earlier contracts, which this run must not break.
    others: list[Contract] = field(default_factory=list)
    # Approved ones that never passed (contract/unproven.py), while nothing says what of them works: until the
    # replay before the first turn, and for the whole run when that could not run (facts.py: take_up).
    unbuilt: list[Contract] = field(default_factory=list)
    stack: ExitStack = field(default_factory=ExitStack)
    app: RunningApp | None = None
    # Why the app did not start when that was last tried; '' when it started, or when nothing was tried yet.
    app_error: str = ""
    # Why a service of `[[app.services]]` did not get ready when the app was last started; '' when all did.
    service_error: str = ""
    # The copy of the project's secret files from before the first turn (graph/kept_secrets.py).
    kept: KeptSecrets | None = None
    # The services this run had ready so far: what one left on its port is the run's own when it is found again.
    services_started: StartedServices = field(default_factory=StartedServices)
    # The app was started, or started again, when it was last looked at (nodes.py: _start_app) or before a replay
    # since (replays.py), and that worked: no other attempt was replayed on it. A cause outside the code is then not
    # cured by one more restart (#353).
    app_is_new: bool = False
    # What the person can do about it (`ServiceStartError.fix`).
    service_fix: str = ""
    # `RunningApp.needs_install` while there is no app: the next start installs what a turn or a revert changed.
    needs_install: bool = False
    outcome: RunOutcome | None = None
    # The state as the last finished node left it; what a stopped run is reported from.
    mirror: dict[str, Any] = field(default_factory=dict)
    started: float = field(default_factory=time.monotonic)
    base_elapsed: float = 0.0
    _results: dict[int, RunResult] = field(default_factory=dict)
    # How the pages looked, by attempt (0: the project as it was found), and what was found in it (graph/look.py).
    looks: dict[int, Looks] = field(default_factory=dict)
    look_findings: dict[int, list[Finding]] = field(default_factory=dict)
    marks_gone: dict[int, list[Mark]] = field(default_factory=dict)  # by attempt: what told items of a list apart (graph/restyle.py)
    # What was read about the task besides its goal, by kind; each kind is read once (``sources``).
    _sources: dict[str, list[ContextSource]] = field(default_factory=dict)

    def model_for(self, agent: str) -> BaseChatModel | None:
        return self.models.get(agent) or self.model

    def coder(self, state: Mapping[str, Any], n: int) -> CodingAgentAdapter:
        """The coding agent attempt ``n`` is built with: the second one from the attempt the run switched at."""
        at = state.get("escalated_at")
        return self.escalation if self.escalation is not None and at is not None and n >= at else self.agent

    def secrets(self) -> list[str]:
        """What no agent of this run may be sent: the passwords and codes ``[auth]`` types, and the keys in the environment.

        The same list ``contexer test`` gives its agents. A page, a diff or a log can show the test
        account's password, and only this list tells the masker what it is.
        """
        config = self.config()
        typed = sign_in_secrets(config.auth) if config is not None else []
        return [*typed, *credential_values(self.url or ""), *environment_secrets()]

    def for_the_coder(self, prompt: str) -> str:
        """``prompt`` as the coding agent is sent it: masked, but for a local database that the contracts name."""
        named = [text for contract in (self.contract, *self.others) if contract is not None for text in _texts(contract.model_dump())]
        return masked_for_agent(prompt, self.secrets(), keep=list(dict.fromkeys(local_databases_in("\n".join(named)))))

    def config(self) -> ProjectConfig | None:
        """``contexer.toml`` as the guard keeps it, the one every replay of this run uses; None when it is not valid.

        The app's own code runs between the guard's look after a turn and a replay (its server, an install), and
        could rewrite the file then: what it writes is never read, and ``finalize`` ends the run for it.
        """
        try:
            if self.guard is None:
                return load_project_config(self.project)
            return parse_project_config(self.guard.saved.get(CONFIG_FILE), self.project / CONFIG_FILE)
        except ProjectConfigError:
            return None

    def app_start(self) -> str:
        """``[app] start`` of contexer.toml, for the coding agent's prompt (``controller/prompts.py: how_checked``).

        '' when the project names no command, when its file is not valid, and with ``--url``: then the person runs
        the app, and how is theirs to know.
        """
        config = None if self.url else self.config()
        return (config.app.start or "").strip() if config is not None else ""

    def sources(self, state: Mapping[str, Any], kinds: Sequence[str] = ("issue", "instructions", "intent")) -> list[ContextSource]:
        """What was written about the task besides its goal (``crew/context_sources.py``), for an agent's task.

        The instruction files come from the snapshot taken before the coding agent's first turn, so
        nothing the agent writes into them is read here. The intent comes from the store, which the
        guard puts back after every turn. The issue is asked for once. Each kind is read the first
        time an agent needs it, and the run says then what was read.
        """
        new: list[ContextSource] = []
        unread = ""
        for kind in kinds:
            if kind in self._sources:
                continue
            found: list[ContextSource] = []
            if kind == "instructions":
                found = instruction_sources(partial(self.shadow.read_file, state["snapshots"]["0"]))
            elif kind == "issue":
                origin = state.get("goal_origin") or (self.contract.origin if self.contract is not None else "")
                number = github_issues.issue_number(origin)
                discussion = github_issues.read_discussion(self.project, number) if number is not None else None
                if discussion is not None:
                    source = issue_source(origin, discussion)
                    found = [source] if source is not None else []
                elif number is not None:
                    unread = f"the comments on {origin.strip()} could not be read"
            elif kind == "intent":
                source = intent_source(self._intent(state.get("intent_id") or ""))
                found = [source] if source is not None else []
            self._sources[kind] = found
            new += found
        if new or unread:
            said = ", ".join(part for part in (sources_read(new), unread) if part)
            self.event("strategy", f"Context read: {said}", sources=[source.name for source in new])
        return [source for kind in kinds for source in self._sources.get(kind, [])]

    def behaviours(self, state: Mapping[str, Any]) -> list[str]:
        """The behaviours the Intent agent drafted from the goal, as the store holds them (the guard puts it back)."""
        spec = self._intent(state.get("intent_id") or "")
        return list(spec.behaviours) if spec is not None else []

    def asked_for(self, state: Mapping[str, Any]) -> list[str]:
        """What the person asked for, in their words: the goal and every correction. Nothing a model drafted."""
        spec = self._intent(state.get("intent_id") or "")
        goal = [self.contract.goal] if self.contract is not None else []
        return goal + ([correction.text for correction in spec.corrections] if spec is not None else [])

    def wanted_gone(self) -> list[str]:
        """The names and texts that checks a person approved expect to be hidden or absent: they asked for that too.

        Only those. A name a check clicks or wants to see is one the page has to keep. Checks that `--yes` approved
        are a model's word for what was asked.
        """
        contract = self.contract
        if contract is None or contract.approval is None or approved_automatically(contract.approval.by):
            return []
        expected = [e for criterion in contract.criteria if criterion.check is not None for e in criterion.check.expect]
        gone = [e.target for e in expected if e.target is not None and (e.kind == "hidden" or (e.kind == "count" and e.max == 0))]
        return [name for target in gone for name in (target.name, target.text, target.label, target.placeholder) if name]

    def assumed(self, state: Mapping[str, Any]) -> list[str]:
        """What the draft took without asking and leaves nothing of the goal out; what does is ``contract.narrowed`` (#371)."""
        spec = self._intent(state.get("intent_id") or "")
        return smaller_choices(spec.assumptions, self.contract.narrowed if self.contract is not None else []) if spec is not None else []

    def _intent(self, intent_id: str) -> IntentSpec | None:
        try:
            if intent_id:
                return self.intents.load(intent_id) if self.intents.exists(intent_id) else None
            return self.intents.find(self.contract.goal) if self.contract is not None else None
        except (IntentError, OSError, ValueError):
            return None

    def spent(self, coding_usd: float) -> str:
        """Tell the budget what the coding agent has spent; returns why the whole run must stop, or ''.

        Any limit that is reached stops the run, the token limit of Contexer's own agents too: a run
        whose agents may no longer be asked would otherwise go on paying for coding turns under rules.
        """
        if self.budget is None:
            return ""
        self.budget.other_usd = coding_usd
        return self.budget.exhausted()

    def event(self, kind: str, message: str, *, app_log: str = "", **data: Any) -> None:
        """Say what happened, in words for a log and with data for a view. ``app_log``: ``RunEvent.log``."""
        self.on_event(kind, message)
        if self.on_detail is not None:
            self.on_detail(RunEvent(kind, message, data, self.elapsed(), app_log))

    def command_event(self, command: ProjectCommand, ran: CommandRun | None) -> None:
        """A project command the review runs: ``command-start`` as it starts, ``command`` with its seconds as it ends."""
        if ran is None:
            self.event("command-start", f"Running {command.shown}", actor="contexer", name=command.name, command=command.shown)
            return
        said = f"{command.shown} {ran.status.replace('_', ' ')} in {ran.seconds:g}s"
        if ran.retried:  # run twice on the same files (REL-19): both ends are said
            said = f"{command.shown} failed in {ran.first_seconds:g}s, then {ran.status.replace('_', ' ')} in {ran.seconds:g}s"
            said += " with no change: unstable" if ran.unstable else ""
        if ran.status == "failed" and ran.failed_before:
            said += "; it was failing before this change too"
        self.event(
            "command",
            said,
            actor="contexer",
            name=command.name,
            command=command.shown,
            status=ran.status,
            exit_code=ran.exit_code,
            seconds=ran.seconds,
            retried=ran.retried,
            before=ran.before,
        )

    def detail(self, kind: str, **data: Any) -> None:
        """Something a view needs and a log does not: the list of checks, the start of an attempt, the end."""
        if self.on_detail is not None:
            self.on_detail(RunEvent(kind, "", data, self.elapsed()))

    def elapsed(self) -> float:
        return self.base_elapsed + (time.monotonic() - self.started)

    # -- results: kept on disk too, so a resumed run can still write its repair prompt -----

    def attempt_dir(self, n: int) -> RunDir:
        path = self.run.path / f"attempt-{n}"
        path.mkdir(parents=True, exist_ok=True)
        return RunDir(run_id=f"{self.run.run_id}/a{n}", path=path)

    def save_result(self, n: int, result: RunResult) -> None:
        self._results[n] = result
        write_whole(self.attempt_dir(n).path / _RESULT_FILE, result.model_dump_json())

    def result(self, n: int | None) -> RunResult | None:
        if n is None:
            return None
        if n not in self._results:
            path = self.run.path / f"attempt-{n}" / _RESULT_FILE
            if not path.is_file():
                return None
            self._results[n] = RunResult.model_validate_json(path.read_text(encoding="utf-8"))
        return self._results[n]

    # -- corrections -----------------------------------------------------------------------

    def take_correction(self) -> str:
        """A correction the person gave since the last time this was asked, or ''.

        Without a model nothing can redraft the checks, so the correction is reported and dropped
        rather than half-applied. A run that replaces how the pages look drafts nothing from one (graph/restyle.py).
        """
        drafts = self.contract is None or self.contract.restyle is None
        text = (self.pending_correction or "").strip()
        self.pending_correction = None
        if not text and self.corrections is not None:
            text = (self.corrections() or "").strip()
        if text and self.model is None and drafts:
            self.event(
                "strategy",
                "A correction was given, but no model is configured to redraft the checks, so it was not applied. "
                "Run `contexer setup`, or edit the contract and approve it.",
            )
            return ""
        return text

    # -- what defines done -------------------------------------------------------------------

    def recapture_guard(self) -> dict[str, str]:
        """Accept the files that define done as they are now (Contexer just wrote them); returns their digests.

        The digests are also kept outside the project (``contract/runrecord.py``), where a resume compares them.
        """
        self.guard = ContractGuard(self.project)
        digest = guard_digest(self.guard)
        try:
            keep_guard(self.project, self.run.run_id, digest)
        except (OSError, ValueError) as exc:
            # The run goes on; a resume finds the record behind the checkpoint and refuses, which is the safe side.
            self.event("strategy", f"What defines done could not be noted outside the project ({type(exc).__name__}), so this run cannot be resumed.")
        return digest

    def close_app(self) -> None:
        self.stack.close()
        self.app = None
        for line in self.services_started.left_running():
            self.event("app", line)


def guard_digest(guard: ContractGuard) -> dict[str, str]:
    return {name: hashlib.sha256(content).hexdigest() for name, content in sorted(guard.saved.items())}
