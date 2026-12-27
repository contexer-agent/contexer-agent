"""The draft suite: can the checks drafted before a feature exists be used as they are? (#352)

Checks are drafted when the app does not have the feature yet. Four live drafts on two real apps were judged by
reading, not replayed: 21 of their 28 checks could pass on no app that does what the goal says, and 27 of 28 if
the app chooses its own names. Most named an item with no name where the page has two, or one that is in two
lists. The other suites replay contracts written with the finished app at hand, so none of them shows this.

A case is one file, ``bench/draft/<case>.toml``: a fixture app, its goal as a person would write it, and edits
(``file``, ``find``, ``put``; with no ``find`` the whole file is written) that are laid on the app in this order::

    [[before]]       the app before the feature
    [[drafted_on]]   on that, what the person's project was like while drafting, when it was not like the case's own
    [[after]]        on `before`, the correct app with the feature
    [bugs.<id>]      on `after`, one seeded bug
    [drafts.<name>]  a recorded reply of a drafting model, and how each check must score; ``good`` is the reference

The draft is made by the code the user's command runs, never by a shortcut of this module:

* ``contract-draft``: ``cli/gate_cli.py: draft_on_the_app``, which ``contexer contract draft`` calls too.
* ``run``: ``graph/engine.py: GraphController.run_goal``, as ``contexer run`` drives it when its own agents
  have a model. The suite answers the approval question with no, so nothing is built. It keeps what was asked.

What comes out is replayed as it is on ``before``, on ``after`` and, when usable, on each bug. The scoring is in
``draft_score.py``. With no model the recorded replies are used: that tests the scoring and measures nobody.

What stands in the way of a score is an error and never a 0: an app or a browser that does not start, a model
that never answers, a case whose own reference draft does not pass on the correct app.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import tomllib
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

from contexer.agents.base import AgentTurn, CodingAgentAdapter
from contexer.appserver import AppStartError, open_app
from contexer.bench.draft_score import (
    BugRun,
    DraftBenchReport,
    DraftRun,
    could_not_run,
    left_out,
    not_usable,
    own_ids,
    score_checks,
)
from contexer.bench.runner import FixtureApp, Variant, Workspace, _summarise
from contexer.config.project import load_project_config
from contexer.contract import Contract, ContractStore
from contexer.contract.models import utc_now
from contexer.contract.store import CONTEXER_DIR
from contexer.evidence.rundir import RUNS_DIR, RunDir
from contexer.gate.models import RunResult
from contexer.gate.session import VerificationSession
from contexer.llm.base import LLMProvider, LLMResponse
from contexer.llm.structured import parse_json_object
from contexer.verification.checks import CheckResult
from contexer.verification.runner import CheckRunner
from contexer.verification.verifier import Verifier
from contexer.workflow.criteria import GoalAnalyzer

CONTRACT_DRAFT, RUN = "contract-draft", "run"
DRAFTERS = (CONTRACT_DRAFT, RUN)
REFERENCE = "good"


# -- the cases ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Edit:
    file: str
    put: str
    find: str = ""

    def lay(self, folder: Path) -> None:
        path = folder / self.file
        text = self.put
        if self.find:
            was = path.read_text(encoding="utf-8")
            if was.count(self.find) != 1:
                raise ValueError(f"{self.file} has {was.count(self.find)} times what an edit looks for, not once: {self.find[:60]!r}")
            text = was.replace(self.find, self.put)
        path.write_text(text, encoding="utf-8", newline="\n")


@dataclass(frozen=True)
class RecordedDraft:
    """A drafting model's reply, kept in a file, and what the scoring must say of it."""

    name: str
    what: str
    reply: dict[str, Any]
    usable: bool
    labels: dict[str, str]  # criterion id -> its label, or why it is no check of its own
    caught: tuple[str, ...]


@dataclass(frozen=True)
class DraftCase:
    name: str
    app: FixtureApp
    goal: str
    shape: str
    before: tuple[Edit, ...]
    drafted_on: tuple[Edit, ...]
    after: tuple[Edit, ...]
    bugs: dict[str, Edit]
    drafts: tuple[RecordedDraft, ...] = field(repr=False)
    digest: str = ""

    @property
    def reference(self) -> RecordedDraft:
        return next(d for d in self.drafts if d.name == REFERENCE)

    def lay(self, workspace: Workspace, *edits: Edit) -> Path:
        """The app before the feature with ``edits`` on it, in a workspace that starts clean."""
        work = workspace.materialise()
        for edit in (*self.before, *edits):
            edit.lay(work)
        return work


def load_cases(cases_root: Path, fixtures_root: Path, only: Sequence[str] | None = None) -> list[DraftCase]:
    """The cases of ``cases_root`` in name order. ValueError names a case that is not whole, or a name no case has."""
    paths = {path.stem: path for path in sorted(cases_root.glob("*.toml"))}
    unknown = [name for name in only or () if name not in paths]
    if unknown:
        raise ValueError(f"no draft case named '{unknown[0]}' in {cases_root}. The cases: {', '.join(paths) or 'none'}")
    return [_load_case(path, fixtures_root) for name, path in paths.items() if not only or name in only]


def _load_case(path: Path, fixtures_root: Path) -> DraftCase:
    try:
        text = path.read_text(encoding="utf-8")
        told = tomllib.loads(text)
        root = fixtures_root / told["app"]
        if not (root / "app").is_dir():
            raise ValueError(f"no fixture app '{told['app']}' in {fixtures_root}")
        if REFERENCE not in told["drafts"]:
            raise ValueError(f"it has no [drafts.{REFERENCE}]: the draft that shows the correct app can be proven")
        before, drafted_on, after = (tuple(Edit(**edit) for edit in told.get(name, ())) for name in ("before", "drafted_on", "after"))
        if not after:
            raise ValueError("it has no [[after]]: the correct app with the feature")
        return DraftCase(
            name=path.stem,
            app=FixtureApp(name=root.name, root=root, contracts=[]),
            goal=told["goal"],
            shape=told["shape"],
            before=before,
            drafted_on=drafted_on,
            after=after,
            bugs={name: Edit(bug["file"], bug["put"], bug["find"]) for name, bug in sorted(told["bugs"].items())},
            drafts=tuple(_load_draft(name, draft) for name, draft in told["drafts"].items()),
            digest=hashlib.sha256(text.encode()).hexdigest()[:12],
        )
    except KeyError as exc:
        raise ValueError(f"the draft case {path.stem} has no {exc}") from exc
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError(f"the draft case {path.stem} cannot be read: {exc}") from exc


def _load_draft(name: str, draft: Mapping[str, Any]) -> RecordedDraft:
    items: list[dict[str, Any]] = []
    labels: dict[str, str] = {}
    seen: Counter[str] = Counter()
    for told in draft["checks"]:
        cid = told["id"]
        seen[cid] += 1
        labels[f"{cid}-{seen[cid]}" if seen[cid] > 1 else cid] = told["label"]
        items.append({"id": cid, "description": told["description"], "check": {k: told[k] for k in ("steps", "expect") if k in told}})
    return RecordedDraft(name, draft["what"], {"summary": name, "acceptance_criteria": items}, draft["usable"], labels, tuple(draft.get("caught", ())))


# -- the models a draft is asked of ------------------------------------------------------------------


class RecordedModel(LLMProvider):
    """Answers the first drafting call with a recorded reply and refuses any other.

    The command asks a second time when a draft can be improved. Nothing is recorded for that, and a call that
    fails keeps the first draft, as it does for a user: the draft that is scored is the one in the file.
    """

    def __init__(self, reply: dict[str, Any]) -> None:
        self._replies = [json.dumps(reply)]

    @property
    def name(self) -> str:
        return "recorded"

    @property
    def model(self) -> str:
        return "recorded-reply"

    async def generate(self, prompt: str | list[Any], system_instruction: str | None = None, **kwargs: Any) -> LLMResponse:
        if not self._replies:
            raise LookupError("no reply is recorded for a second call")
        return LLMResponse(text=self._replies.pop(), model=self.model)

    def validate_configuration(self) -> tuple[bool, str | None]:
        return True, None


class _Counted(LLMProvider):
    """Passes every call on, keeps the replies, and counts the calls and the tokens the provider reports."""

    def __init__(self, inner: LLMProvider) -> None:
        self._inner = inner
        self.calls = self.tokens_in = self.tokens_out = 0
        self.replies: list[str] = []

    @property
    def name(self) -> str:
        return self._inner.name

    @property
    def model(self) -> str:
        return self._inner.model

    async def generate(self, prompt: str | list[Any], system_instruction: str | None = None, **kwargs: Any) -> LLMResponse:
        self.calls += 1
        response = await self._inner.generate(prompt, system_instruction, **kwargs)
        self.replies.append(response.text)
        usage = response.usage or {}
        self.tokens_in += int(usage.get("prompt_tokens") or 0)
        self.tokens_out += int(usage.get("completion_tokens") or 0)
        return response

    def validate_configuration(self) -> tuple[bool, str | None]:
        return self._inner.validate_configuration()

    def written(self, contract: Contract) -> list[Any]:
        """The items of the reply ``contract`` was made of: the one that has most of its descriptions."""
        wanted = {c.description for c in contract.criteria}
        return max(map(_items, self.replies), key=lambda items: sum(1 for i in items if isinstance(i, dict) and i.get("description") in wanted), default=[])


def _items(reply: str) -> list[Any]:
    try:
        items = parse_json_object(reply, expect_key="acceptance_criteria").get("acceptance_criteria")
    except ValueError:
        return []
    return items if isinstance(items, list) else []


# -- drafting, by the way each command drafts -----------------------------------------------------------


class _NotScored(Exception):
    """Something other than the draft is why there is nothing to score."""


@dataclass
class _Drafted:
    """What a command ended with. No contract: it saved none, and ``why`` is what it told the person."""

    contract: Contract | None
    why: str = ""
    written: Sequence[Any] = ()  # the checks as the model wrote them
    shown: str = ""  # the outline of the app the model was given
    # The command's own replay of the draft on the app it was drafted on, when it made one: criterion id -> result.
    tried: dict[str, CheckResult] = field(default_factory=dict)


async def _contract_draft(work: Path, goal: str, model: LLMProvider, run: DraftRun, *, signed_out: bool) -> _Drafted:
    from contexer.cli.gate_cli import draft_on_the_app
    from contexer.gate.session import SignInFailed

    counted = _Counted(model)
    analyzer = GoalAnalyzer(llm_provider=counted)
    try:
        drafted = await draft_on_the_app(work, goal, analyzer, ContractStore(work).unique_id(goal), signed_out=signed_out)
    except SignInFailed as exc:  # the command drafts nothing then, which says nothing about a drafter
        raise _NotScored(f"the sign-in failed, so nothing was drafted: {exc}") from exc
    finally:
        run.calls, run.tokens_in, run.tokens_out = counted.calls, counted.tokens_in, counted.tokens_out
    if drafted.start_error:
        raise _NotScored(f"the app before the feature did not start: {drafted.start_error}")
    if drafted.contract.source == "rules" and not counted.replies:
        raise _NotScored(f"the model did not answer: {analyzer.last_error}")
    run.model, run.redraft, run.pages = analyzer.drafted_by or counted.model, analyzer.redraft_line, list(drafted.grounding.pages)
    written = counted.written(drafted.contract)
    return _Drafted(drafted.contract, written=written, shown=drafted.grounding.ui_snapshot, tried=_check_results(drafted.preview))


class _NeverBuilds(CodingAgentAdapter):
    """The coding agent of a run whose checks are never approved. A turn asked of it is a fault, not a result."""

    name = "none"

    async def run_turn(self, workdir: Path, prompt: str, **_: Any) -> AgentTurn:  # type: ignore[override]
        raise RuntimeError("the draft suite approves no checks, so no coding turn should start")


_PAGE = re.compile(r'<untrusted source="page">\n(.*?)\n</untrusted>', re.DOTALL)  # crew/untrusted.py, in the Intent agent's task


async def _run_draft(work: Path, goal: str, model: Any, models: Mapping[str, Any], run: DraftRun, *, signed_out: bool) -> _Drafted:
    from contexer.controller import RunSettings
    from contexer.crew.transcript import AGENTS_DIR, read_transcript
    from contexer.graph import GraphController

    asked: list[tuple[Contract, dict[str, Any]]] = []

    def ask(request: dict[str, Any]) -> dict[str, Any]:
        if request.get("kind") == "approve":
            asked.append((ContractStore(work).load(str(request["contract_id"])), request))
        return {"approve": False, "answer": ""}

    settings = RunSettings(signed_out=signed_out)
    outcome = await GraphController(work, _NeverBuilds(), settings=settings, model=model, models=dict(models), ask=ask).run_goal(goal)
    for used in outcome.agents:
        run.calls += used.steps
        run.tokens_in += used.tokens_in
        run.tokens_out += used.tokens_out
        run.model = used.model or run.model
        if used.cost_usd is not None:
            run.cost_usd = (run.cost_usd or 0.0) + used.cost_usd
    path = work / CONTEXER_DIR / RUNS_DIR / outcome.run_id / AGENTS_DIR / "intent.jsonl"
    said = read_transcript(path) if path.is_file() else []
    if not asked:
        # The run ended before anybody was asked. The Intent agent's own record says whether its model ever answered.
        ends = [line.get("status") for line in said if line.get("event") == "end"]
        if not any(status not in ("model_error", "timeout") for status in ends):
            raise _NotScored(outcome.reason)
        return _Drafted(None, outcome.reason)
    contract, request = asked[-1]
    if request.get("no_app"):
        raise _NotScored(f"the app before the feature did not start: {request['no_app']}")
    run.pages = [str(page) for page in request.get("drafted_from") or ()]
    submitted = [call["args"]["checks"] for line in said for call in line.get("tool_calls") or () if (call.get("args") or {}).get("checks")]
    task = next((str(line.get("input") or "") for line in said if line.get("event") == "start"), "")
    return _Drafted(contract, written=submitted[-1] if submitted else (), shown="\n".join(_PAGE.findall(task)))


# -- replaying ---------------------------------------------------------------------------------------------


class Replayed(NamedTuple):
    """A contract replayed on one variant: each check's result, and the ids the gate would not pass."""

    results: dict[str, CheckResult]
    refuted: list[str]
    unverified: list[str]


def _check_results(result: RunResult | None) -> dict[str, CheckResult]:
    outcomes = result.contracts if result is not None else []
    return {
        r.criterion_id: r.check_result
        for outcome in outcomes
        for r in (outcome.verification.criteria_results if outcome.verification else [])
        if r.check_result is not None
    }


async def replay(work: Path, contract: Contract) -> Replayed:
    """``contract`` replayed on the app in ``work`` as the gate replays one, with no model."""
    run_dir = RunDir.create(work)
    session = VerificationSession(work, run_dir, verifier=Verifier(llm_provider=None, runner=CheckRunner()))
    with open_app(work, log_path=run_dir.server_log, strict=True) as app:
        result = await session.verify(app, [contract.approved_by("bench")])
    if result.decision.outcome == "error":
        raise _NotScored(f"the checks could not be replayed: {'; '.join(result.decision.reasons)}")
    summary = _summarise(Variant(app="", kind="good", name=""), 0, result, 0.0)
    return Replayed(_check_results(result), summary.refuted, summary.unverified)


def _measured(contract: Contract, results: dict[str, CheckResult], where: str) -> None:
    """Refuse results that say nothing about a check: a check that was not replayed, or that could not run."""
    for criterion in contract.criteria:
        if criterion.check is None:
            continue
        why = could_not_run(results[criterion.id]) if criterion.id in results else "it was not replayed"
        if why:
            raise _NotScored(f"{criterion.id} could not be tried on {where}: {why}")


async def _replay_all(work: Path, contract: Contract, where: str) -> Replayed:
    done = await replay(work, contract)
    _measured(contract, done.results, where)
    return done


# -- the suite ------------------------------------------------------------------------------------------------


async def run_draft_bench(
    cases: Iterable[DraftCase],
    *,
    drafter: str = CONTRACT_DRAFT,
    model: Any = None,
    models: Mapping[str, Any] | None = None,
    repeats: int = 1,
    on_run: Callable[[DraftRun], None] | None = None,
) -> DraftBenchReport:
    """Draft every case on the app before its feature and score the drafts on the correct app after it.

    ``model`` is what the drafter asks: an ``LLMProvider`` for ``contract-draft``, a chat model for ``run``, whose
    agents can each have their own in ``models``. None: the recorded drafts, through ``contract-draft``.
    """
    started = time.monotonic()
    listed = list(cases)
    recorded = model is None
    if recorded and drafter != CONTRACT_DRAFT:
        raise ValueError(f"no drafts are recorded for {drafter}: it needs a model")
    digests = {case.name: case.digest for case in listed}
    report = DraftBenchReport(started_at=utc_now(), drafter=drafter, recorded=recorded, repeats=repeats, cases=list(digests), digests=digests)
    for case in listed:
        with Workspace(case.app) as workspace:
            broken = "" if recorded else await _broken(case, workspace)
            for repeat in range(repeats):
                for draft in case.drafts if recorded else (None,):
                    run = DraftRun(case=case.name, draft=draft.name if draft is not None else "", repeat=repeat, seeded=len(case.bugs), error=broken)
                    if not broken:
                        await _one(case, draft, drafter, model, models or {}, workspace, run)
                    report.runs.append(run)
                    if on_run is not None:
                        on_run(run)
    report.duration_seconds = time.monotonic() - started
    return report


async def _broken(case: DraftCase, workspace: Workspace) -> str:
    """Why this case can score nobody: its reference draft does not pass on the correct app. '' when it does."""
    analysis = await GoalAnalyzer(llm_provider=RecordedModel(case.reference.reply)).analyze(case.goal)
    contract = Contract.from_analysis(analysis, "reference")
    try:
        before = await _replay_all(case.lay(workspace), contract, "the app before the feature")
        after = await _replay_all(case.lay(workspace, *case.after), contract, "the correct app")
    except (AppStartError, _NotScored) as exc:
        return f"the case could not be run: {exc}"
    why = not_usable(contract, score_checks(contract, before.results, after.results))
    return f"the case is broken, its reference draft is not usable: {why}" if why else ""


async def _one(
    case: DraftCase, draft: RecordedDraft | None, drafter: str, model: Any, models: Mapping[str, Any], workspace: Workspace, run: DraftRun
) -> None:
    """Make one draft, replay it, and write what came of it into ``run``."""
    began = time.monotonic()
    try:
        work = case.lay(workspace, *case.drafted_on)
        signs_in = load_project_config(work).auth is not None
        # The commands stop at a sign-in page without `[auth]` (#407). A case drafted on such a project means it, as
        # `--signed-out` does. For any other case the stop would be a fault, and is not to be hidden here.
        meant = bool(case.drafted_on) and not signs_in
        if drafter == RUN:
            drafted = await _run_draft(work, case.goal, model, models, run, signed_out=meant)
        else:
            drafted = await _contract_draft(work, case.goal, model if draft is None else RecordedModel(draft.reply), run, signed_out=meant)
        if run.pages and signs_in and "(after sign-in" not in run.pages[0]:
            raise _NotScored(f"the sign-in failed while drafting, so the drafter was shown {run.pages[0]} signed out")
        await _score(case, drafted, workspace, run)
    except Exception as exc:  # noqa: BLE001 - nothing was measured: said, and never counted as a bad draft
        run.error, run.usable, run.checks, run.bugs = _said(exc), False, [], []
    run.seconds = round(time.monotonic() - began, 1)
    if draft is not None and not run.error:
        run.mismatches = _mismatches(draft, run)


def _said(exc: Exception) -> str:
    why = str(exc) if isinstance(exc, (_NotScored, AppStartError)) else f"{type(exc).__name__}: {exc}"
    return " ".join(why.split())[:500] or type(exc).__name__


async def _score(case: DraftCase, drafted: _Drafted, workspace: Workspace, run: DraftRun) -> None:
    """Replay a draft on the case's own project and, when that does not make it usable, on the project it was drafted on.

    A draft made where no sign-in is set up may sign in by itself, which is right there and fails where the
    replay is signed in already. The scores are those of the project where more of its checks pass.
    """
    if drafted.contract is None:
        run.why_not = f"the command ended with no checks: {drafted.why}"
        return
    if not run.pages:  # every case has a page: it was not read, which is no fault of the draft
        raise _NotScored("the drafter was shown no page of the app")
    contract = own_ids(drafted.contract)
    run.source, run.contract = contract.source, drafted.contract.to_file_dict()
    run.left_out = left_out(drafted.written, drafted.contract)
    # The command shows its own trial to the model: one that could not run spoils the draft, not only the score.
    spoiled = next((why for result in drafted.tried.values() if (why := could_not_run(result))), "")
    if spoiled:
        raise _NotScored(f"the command could not try its own draft: {spoiled}")
    ids = {c.id for c in contract.criteria if c.check is not None}
    best = (False, -1)
    project: tuple[Edit, ...] = ()
    for laid in dict.fromkeys(((), case.drafted_on)):
        before = drafted.tried
        if laid != case.drafted_on or ids - before.keys():  # the command's trial was not of this project, or not of every check
            before = (await _replay_all(case.lay(workspace, *laid), contract, "the app before the feature")).results
        after = await _replay_all(case.lay(workspace, *laid, *case.after), contract, "the correct app")
        checks = score_checks(contract, before, after.results, drafted.shown)
        why = not_usable(contract, checks)
        if (rank := (not why, sum(1 for check in checks if check.after))) > best:
            best, project, run.checks, run.why_not = rank, laid, checks, why
        if not why:
            break
    run.usable, run.scored_on = not run.why_not, "Scored on the project as it was while drafting." if project else ""
    if not run.usable:
        return  # nobody could build this app against it, so what it would catch is not asked
    for name, bug in case.bugs.items():
        try:
            seen = await _replay_all(case.lay(workspace, *project, *case.after, bug), contract, "the app with the bug")
        except Exception as exc:  # noqa: BLE001 - this bug was not measured; what the draft scored stands
            run.bugs.append(BugRun(bug=name, verdict="not measured", why=_said(exc)))
            continue
        verdict = "caught" if seen.refuted else "flagged" if seen.unverified else "missed"
        run.bugs.append(BugRun(bug=name, verdict=verdict, by=seen.refuted or seen.unverified))


def _mismatches(draft: RecordedDraft, run: DraftRun) -> list[str]:
    """Where the scoring differs from what the recorded draft's file says of it."""
    said: list[str] = []
    if run.usable != draft.usable:
        said.append(f"usable is {run.usable}, the file says {draft.usable}" + (f" ({run.why_not})" if run.why_not else ""))
    found = {item.id: (item.why, "") for item in run.left_out} | {c.id: (str(c.label), c.why) for c in run.checks if c.runs and not c.added}
    for cid in sorted({*found, *draft.labels}):
        label, why = found.get(cid, ("not in the draft", ""))
        wanted = draft.labels.get(cid, "nothing of it")
        if label != wanted:
            said.append(f"{cid} is '{label}', the file says '{wanted}'" + (f" ({why})" if why else ""))
    caught = {bug.bug for bug in run.bugs if bug.verdict == "caught"}
    if caught != set(draft.caught):
        said.append(f"caught {', '.join(sorted(caught)) or 'no bug'}, the file says {', '.join(sorted(draft.caught)) or 'no bug'}")
    return said
