"""Results of verifying an application against its contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from contexer.addresses import ShownAddress
from contexer.contract.models import Contract, ContractStatus
from contexer.contract.reading import Narrowed
from contexer.observer.models import BrowserObservation
from contexer.oneline import one_line
from contexer.verification.models import CriterionResult, VerificationResult

GateOutcome = Literal["pass", "fail", "needs_action", "error"]
JudgedPolicy = Literal["advisory", "block"]
# What a check that failed once and then passed on the same code does to the gate ([gate] flaky).
FlakyPolicy = Literal["pass", "fail"]

EXIT_CODES: dict[GateOutcome, int] = {"pass": 0, "fail": 1, "needs_action": 2, "error": 3}


class ContractOutcome(BaseModel):
    """One contract's verification inside a run."""

    contract: Contract
    verification: VerificationResult | None = None
    error: str | None = None

    @property
    def status(self) -> ContractStatus:
        return self.contract.status


# What is known of a check of ``GateDecision.fails_as_found``; every place that names one says it in these words. Not why:
# a migration that forgets a page fails its check on both codes too, and so does a table a coding turn emptied.
AS_FOUND = "also {verb} on the code as it was found, with the data as it is now"
WHOSE_DATA = (
    "That data may be rows the checks stored, rows the change no longer removes, or what the change (a migration, say) or a "
    "coding turn wrote, changed or removed."
)
# What a person is asked to look at, and how a run gets by without that question.
LOOK_AT = (
    "Look at what the change does to the data (a migration, a table made again, a row its form stores that this page cannot show, "
    "a delete that no longer deletes), at what a coding turn did outside the project, and at the rows there are now. "
    "A command that puts the data back before each check ([app] reset in contexer.toml) avoids this question: rows of an earlier check are then never why."
)


class AsFound(BaseModel):
    """What an earlier check saw that passed before the run and fails now, on the changed code and on the code as it was found (#370)."""

    here: str = ""
    there: str = ""


class GateDecision(BaseModel):
    """The verdict a merge gate acts on, with the reasons behind it."""

    outcome: GateOutcome
    reasons: list[str] = Field(default_factory=list)
    verified: int = 0
    refuted: int = 0
    unverified: int = 0
    # Judged or heuristic results that did not count toward the outcome.
    advisory: int = 0
    # Checks of earlier contracts ("contract/check") that already failed before the run and fail now. They did
    # not count toward the outcome, and they are not proven. Only a run has a baseline to know this from.
    stale: list[str] = Field(default_factory=list)
    # Those of `stale` that an earlier run could not judge, and the run (#370): "already failing before this change" is
    # true of them, and leaves out that the change of that run may be why.
    stale_since: dict[str, str] = Field(default_factory=dict)
    # Checks of earlier contracts ("contract/check") that fail in a run whose replay before the first turn did
    # not run (#304). Nothing says whether they passed before: they do not count toward the outcome, nobody is
    # asked to repair them, and they are not proven. `not_judged_why` is why that replay did not run.
    not_judged: list[str] = Field(default_factory=list)
    not_judged_why: str = ""
    # Those of `not_judged` that passed before the run and fail now, and fail in the same way on the code as it was
    # found, on the data as it is now (#370), with what each saw. `fails_as_found_why` is what is known of that data.
    fails_as_found: dict[str, AsFound] = Field(default_factory=dict)
    fails_as_found_why: str = ""
    # Checks ("contract/check") that failed once and then passed on the same code. Under `[gate] flaky = "pass"`
    # they count as verified and change no outcome; each has a caveat, so the terminal, the report, the job
    # summary and the status name it. Under "fail" (`flaky_fails`) each counts as refuted and has a reason.
    flaky: list[str] = Field(default_factory=list)
    # Checks ("contract/check") that passed with a request answered from a fixture file (`[checks.routes]`).
    # They count as verified, and prove the app against the fixture only; each has a caveat (#265).
    stubbed: list[str] = Field(default_factory=list)
    flaky_fails: bool = False
    # The app ran though its install failed or was not made; the sentence is in `caveats`. For the one line of a commit status.
    install_unfinished: bool = False
    # What is true of a decision without having decided it: a flaky pass, an install that failed. Never in `reasons`,
    # which say why the outcome is what it is, and which the MCP server, the stop hook and a repair prompt read as
    # what to fix.
    caveats: list[str] = Field(default_factory=list)
    # Checks of earlier contracts that passed before the run and fail now -> the attempt that broke them.
    regressions: dict[str, int] = Field(default_factory=dict)

    @property
    def exit_code(self) -> int:
        return EXIT_CODES[self.outcome]

    def headline(self) -> str:
        label = {
            "pass": "PASS",
            "fail": "FAIL",
            "needs_action": "NEEDS ACTION",
            "error": "ERROR",
        }[self.outcome]
        flaky = [f"{len(self.flaky)} flaky"] if self.flaky else []  # among the verified ones, or the refuted ones
        stubbed = [f"{len(self.stubbed)} stubbed"] if self.stubbed else []  # always among the verified ones
        among_passed = stubbed if self.flaky_fails else [*flaky, *stubbed]
        passed = f" ({', '.join(among_passed)})" if among_passed else ""
        failed = f" ({flaky[0]})" if self.flaky_fails and flaky else ""
        counts = f"{self.verified} verified{passed}, {self.refuted} refuted{failed}, {self.unverified} unverified"
        if self.advisory:
            counts += f", {self.advisory} advisory"
        if self.stale:
            counts += f", {len(self.stale)} already failing before"
        if self.not_judged:
            counts += f", {len(self.not_judged)} not judged"
        return f"{label}: {counts}"

    @property
    def set_aside(self) -> list[str]:
        """The failing earlier checks that are not this change's: failing before it, or not judged."""
        return [*self.stale, *self.not_judged]

    @property
    def total(self) -> int:
        """Every check the decision saw: proven, failed, undecided, advisory, failing before the run, and not judged."""
        return self.verified + self.refuted + self.unverified + self.advisory + len(self.stale) + len(self.not_judged)

    def proven_count(self) -> str:
        """``all 6 checks`` only when every check was proven; otherwise the count out of the total, ``6 of 9 checks``.

        Seen on a real project: a commit said "proved all 6 checks" while 9 were replayed and 3 earlier ones
        were failing before the change. Every sentence that says how much was proven starts from here.
        """
        return f"all {self.verified} checks" if self.verified == self.total else f"{self.verified} of {self.total} checks"

    def not_proven(self, names: int = 5) -> str:
        """What stands beside the proven checks, as one clause with no full stop, or '' when nothing does.

        At most ``names`` of the checks that were failing before are named, each on one line and cut to 80
        characters: an id is whatever a contract calls its check, and this is written into one line of a
        commit message and a heading.
        """
        parts: list[str] = []
        if self.stale:
            one = len(self.stale) == 1
            named = ", ".join(" ".join(label.split())[:80] for label in self.stale[:names])
            more = f" and {len(self.stale) - names} more" if len(self.stale) > names else ""
            parts.append(
                f"{len(self.stale)} earlier check{' was' if one else 's were'} already failing before this change "
                f"and {'is' if one else 'are'} not proven: {named}{more}"
            )
        for labels, why in ((self.no_baseline, "not replayed before this change"), (list(self.fails_as_found), AS_FOUND)):
            if not labels:
                continue
            one = len(labels) == 1
            named = ", ".join(" ".join(label.split())[:80] for label in labels[:names])
            more = f" and {len(labels) - names} more" if len(labels) > names else ""
            parts.append(
                f"{len(labels)} earlier check{'' if one else 's'} could not be judged ({why.format(verb='fails' if one else 'fail')}) "
                f"and {'is' if one else 'are'} not proven: {named}{more}"
            )
        for count, what in (
            (self.advisory, "judged by a model or a heuristic, not proven"),
            (self.refuted, "seen to fail"),
            (self.unverified, "not decided"),
        ):
            if count:
                parts.append(f"{count} check{' was' if count == 1 else 's were'} {what}")
        return "; ".join(parts)

    def stale_line(self) -> str:
        """What is said of the checks that were failing before the run, or '' when there are none."""
        if not self.stale:
            return ""
        one = len(self.stale) == 1
        line = (
            f"{len(self.stale)} earlier check{' was' if one else 's were'} already failing before this change "
            f"and {'is' if one else 'are'} not proven: {', '.join(self.stale)}."
        )
        return " ".join([line, *(f"{label}: {since}." for label in self.stale if (since := self.since(label)))])

    def since(self, label: str) -> str:
        """For a check of ``stale`` that an earlier run could not judge, since when; '' for any other."""
        run = self.stale_since.get(label)
        return f"not judged since run {run}, whose own change may be why" if run else ""

    @property
    def no_baseline(self) -> list[str]:
        """Those of ``not_judged`` that no replay before the run can judge."""
        return [label for label in self.not_judged if label not in self.fails_as_found]

    def not_judged_line(self) -> str:
        """What is said of the earlier checks that fail and could not be judged, with the reason of each kind, or ''."""
        said: list[str] = []
        if self.no_baseline:
            one = len(self.no_baseline) == 1
            why = f" ({self.not_judged_why.rstrip('.')})" if self.not_judged_why else ""
            said.append(
                f"{len(self.no_baseline)} earlier check{' fails and' if one else 's fail and'} could not be judged: the earlier "
                f"checks were not replayed before this change{why}, so nothing says whether {'it' if one else 'they'} passed "
                f"before. {'It is' if one else 'They are'} not counted against the change, and not proven: {', '.join(self.no_baseline)}."
            )
        if self.fails_as_found:
            one = len(self.fails_as_found) == 1
            why = f" ({self.fails_as_found_why.rstrip('.')})" if self.fails_as_found_why else ""
            said.append(
                f"{len(self.fails_as_found)} earlier check{' fails and' if one else 's fail and'} could not be judged: "
                f"{'it' if one else 'they'} passed before this change, and {'it' if one else 'they'} {AS_FOUND.format(verb='fails' if one else 'fail')}{why}. "
                f"{WHOSE_DATA} {'The check is' if one else 'The checks are'} not counted against the change, and not proven: {', '.join(self.fails_as_found)}."
            )
            said.append(self.to_judge_line())
        return " ".join(said)

    def to_judge_line(self) -> str:
        """What a person has to decide, with what each check saw on both codes and where to look, or ''.

        Code cannot tell whose the data is, so a run that proved its goal beside such a check ends for a person (``graph/nodes.py: finalize``).
        """
        if not self.fails_as_found:
            return ""
        saw = " ".join(
            f"{label} saw, on the change: {seen.here.rstrip('.')}; on the code as it was found: {seen.there.rstrip('.')}."
            for label, seen in self.fails_as_found.items()
        )
        one = len(self.fails_as_found) == 1
        return (
            f"{'An earlier check fails' if one else 'Earlier checks fail'} on both codes and nothing shows why: a person has to decide about "
            f"{', '.join(self.fails_as_found)}. {saw} {LOOK_AT}"
        )


class AttemptRow(BaseModel):
    """One agent attempt, as shown in the report."""

    n: int
    kind: str
    fresh_session: bool = False
    # The coding model of this attempt; set only for a run that switched models, where the attempts differ in it.
    model: str | None = None
    agent_status: str = ""
    agent_summary: str = ""
    agent_error: str | None = None
    changed_files: list[str] = Field(default_factory=list)
    outcome: str = ""
    verified: int = 0
    refuted: int = 0
    unverified: int = 0
    note: str = ""
    duration_seconds: float = 0.0
    cost_usd: float | None = None


class TriageRow(BaseModel):
    """One decision about what to do after an attempt that did not pass (graph engine)."""

    attempt: int
    move: str
    reason: str = ""
    source: str = "rules"  # "model" or "rules"
    rejected: str = ""  # what a model answered when that answer was not used


class ReviewRow(BaseModel):
    """One note from the review of the diff. ``backed`` means code saw it; otherwise it is a model's advice."""

    file: str = ""
    line: int = 0
    severity: str = "low"
    category: str = "other"
    explanation: str = ""
    source: str = "reviewer"
    backed: bool = False
    # Who stands behind it, in words (crew/reviewer.py: found_by). '' in a run.json older than this field.
    found_by: str = ""
    # For a model's note: the line it quotes as code found it (in the file, or among the lines the change
    # removed), and the input it names in its own words. '' when there is none, and in an older run.json.
    quote: str = ""
    quote_removed: bool = False
    case: str = ""
    # For what was measured on a page: the page and its elements as the page names them. Page text, masked; escaped where shown.
    seen: str = ""


class AskedNote(BaseModel):
    """A note the coding agent was asked about on a model's word alone, as it was before that turn."""

    file: str
    line: int = 0
    severity: str = "medium"
    explanation: str = ""

    @property
    def where(self) -> str:
        return f"{self.file}:{self.line}" if self.line else self.file


class NoteRepair(BaseModel):
    """The one repair turn, where notes that only a model stands behind were in it (crew/model_notes.py, #262).

    It says what was done and never that a note is fixed: no program confirmed the fault, before the turn or after it.
    """

    attempt: int
    notes: list[AskedNote] = Field(default_factory=list)
    became: Literal["changed", "unchanged", "undone"]
    files: list[str] = Field(default_factory=list)  # what the turn changed, where it was kept
    outside: list[str] = Field(default_factory=list)  # those of ``files`` the work itself had not touched
    why: str = ""  # for one that was undone or changed nothing: the note of its attempt
    read_again: bool = False  # the Reviewer finished reading the code as it is after the turn
    agent_says: str = ""  # the coding agent's own words, masked and on one line: nobody checked them

    @property
    def changed_since(self) -> list[AskedNote]:
        """The notes whose own file the turn changed. Another one is about code that is as it was, and stands with the review's."""
        return [note for note in self.notes if note.file in self.files] if self.became == "changed" else []

    @property
    def unsettled(self) -> list[AskedNote]:
        """The high notes whose code was changed since: whether the fault is gone is for a person to read before merging."""
        return [note for note in self.changed_since if note.severity == "high"]

    @property
    def line(self) -> str:
        count = f"{len(self.notes)} note{'' if len(self.notes) == 1 else 's'} of a model"
        if self.became != "changed":
            return f"The coding agent was asked about {count}. {self.why}".strip()
        own = [path for path in self.files if path not in self.outside]
        files = (", ".join(one_line(path) for path in own[:3]) or "another file") + (f" and {len(own) - 3} more" if len(own) > 3 else "")
        stand = len(self.notes) - len(self.changed_since)
        standing = f" {stand} of them {'is' if stand == 1 else 'are'} about a file it did not change and stand{'s' if stand == 1 else ''} as before." if stand else ""
        also = f" Also changed: {', '.join(one_line(path) for path in self.outside)}, which the work itself had not touched." if self.outside else ""
        again = "The review read the code again after it" if self.read_again else "The review did not read the code again after it"
        return f"Attempt {self.attempt} changed {files} after {count}.{standing}{also} {again}. No program confirmed that the fault was there or that it is gone."


class CommandRow(BaseModel):
    """One of the project's own commands as the review ran it: how it ended, its seconds and its time limit."""

    command: str
    status: str  # passed, failed, timed_out or not_run
    exit_code: int | None = None
    seconds: float = 0.0
    limit: float | None = None
    # For a command that was not run: why.
    output_tail: str = ""
    # It failed and was run once more with no change: how that first run ended. The fields above are the second run.
    retried: bool = False
    first_exit_code: int | None = None
    first_seconds: float = 0.0
    # How it ended on the project as it was found, before the first turn: passed, failed, unstable, timed_out
    # or not_run. '' when it was not run then, and in an older run.json.
    before: str = ""


class LookFound(BaseModel):
    """One thing the change made on a page, measured in the browser (graph/look.py). Never part of a verdict."""

    rule: str = ""  # its name in look/models.py, which `[look] allow` takes
    family: str = ""  # broken, slop or drift
    said: str = ""  # Contexer's own words and numbers
    seen: str = ""  # the page and its elements as the page names them: page text, masked; escaped where it is shown
    asked_for: bool = False  # the goal asks for it in words
    to_read: bool = False  # broken, by this change for certain: the first line of the run says it (crew/to_read.py)


class LookRow(BaseModel):
    """One page of the goal's checks as it looked before and after the change: pictures by width, inside the run folder."""

    path: str = ""  # page text, masked
    check: str = ""  # contract/check: the page after the change is as this check left it. '': as it opens
    before: dict[int, str] = Field(default_factory=dict)
    after: dict[int, str] = Field(default_factory=dict)
    no_before: str = ""  # why there is no picture before, in Contexer's words
    rest: bool = False  # no check ended on it: it was opened by its address, and is here for what was found on it
    dark_before: str = ""  # the picture for who prefers dark, where the page answers to it
    dark_after: str = ""


class RestyledItem(BaseModel):
    """One thing a person approved to go from a page, and whether it is there after the change, as the browser measured it."""

    said: str  # Contexer's own words and numbers
    path: str = ""  # the page. Page text, masked; escaped where it is shown
    seen: str = ""  # the elements as the page names them: the same
    # "unclear": gone at the usual widths, and at another one there is something that may be it.
    state: Literal["gone", "still there", "not measured", "unclear"]
    widths: list[int] = Field(default_factory=list)  # for one that is not gone: where


class RestyleSummary(BaseModel):
    """What came of a list a person approved to go (`contexer deslop`, graph/restyle.py)."""

    style: Literal["own", "fresh"] = "own"
    look: str = ""  # the name of the look that was chosen: it may be a model's word. '' for the app's own
    items: list[RestyledItem] = Field(default_factory=list)
    by_person: bool = True  # False when only `--yes` approved the list: nobody read it
    cut_short: bool = False  # the run ended (Ctrl+C, a fault) before its pages were measured to the end, or before anything was built


class LookSummary(BaseModel):
    """How the pages looked before and after a run's change. Advice beside the verdict: it passes and fails nothing."""

    mode: str = "report"
    widths: list[int] = Field(default_factory=list)
    pages: int = 0  # pages measured after the change
    why: str = ""  # why none was measured after the change; '' when one was
    partly: str = ""  # why not every page was measured after the change; '' when each was
    why_before: str = ""  # why nothing, or not every page, was measured before the first turn; '' when each was
    new_app: bool = False  # the project held no page before the run: all of it is the change's
    found: list[LookFound] = Field(default_factory=list)
    more: int = 0  # found too, and not listed
    unclear: int = 0  # nothing says whether the change made these: counted, never held against it
    allowed: int = 0  # new, and left out because `[look] allow` names them
    unknown_contrast: int = 0  # texts over an image, a gradient, another layer or a background that changes: contrast not judged
    rows: list[LookRow] = Field(default_factory=list)
    # Not in a run.json of a version that did not look at them: nothing is said of them then.
    rest: int = 0  # of `pages`, those no check ended on: opened by their address once every check had passed
    linked: list[str] = Field(default_factory=list)  # pages opened, before or after the change, only because a page links to them
    not_opened: int = 0  # pages that others link to and that were not opened
    why_not_opened: str = ""  # why no more of them, or of `rest`, were, in Contexer's words; '' when as many were as the settings allow
    dark: bool = False  # a page has a look of its own for who prefers dark, and it was measured too
    frames_left_out: int = 0  # frames of another site on these pages: not the app's, and not looked at
    restyle: RestyleSummary | None = None  # only of a run whose contract has a list of what goes


class AgentRow(BaseModel):
    """What one of Contexer's own agents used in the run."""

    agent: str
    steps: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float | None = None


def records_read_line(calls: int) -> str:
    """The one sentence a run says when its coding agent's tool calls named Contexer's own records; '' for none.

    ``calls`` counts the calls that named a path under ``.contexer/runs`` or ``.contexer/shadow.git``, whether
    the agent's own rules refused them or not (``agents/records.py``). The terminal, the report and a turn's
    notice say it in these words.
    """
    if calls <= 0:
        return ""
    return (
        "The coding agent read or tried to read Contexer's records (.contexer/runs, .contexer/shadow.git): "
        f"{calls} call{'' if calls == 1 else 's'}."
    )


class AgentRunSummary(BaseModel):
    """How a coding agent was driven to the state that was verified."""

    agent: str
    terminal: str
    reason: str = ""
    best_attempt: int | None = None
    attempts: list[AttemptRow] = Field(default_factory=list)
    cost_usd: float = 0.0
    diff: str = ""
    engine: str = "classic"
    triage: list[TriageRow] = Field(default_factory=list)
    agents: list[AgentRow] = Field(default_factory=list)
    intent_id: str = ""
    corrections: list[str] = Field(default_factory=list)
    review: list[ReviewRow] = Field(default_factory=list)
    # The repair turn that a model's notes had a part in. None: there was none, or an older record.
    note_repair: NoteRepair | None = None
    commands: list[CommandRow] = Field(default_factory=list)
    # What a run that succeeded does not know; the same sentences end `reason`.
    caveats: list[str] = Field(default_factory=list)
    # The sentence of the goal the review of a run that succeeded disputes; '' when none, and in an older record.
    disputed: str = ""
    # The flagged checks a run that did not succeed was approved with, in one line, and every flag (contract/kinds.py, #317).
    flagged: str = ""
    approved_flags: list[str] = Field(default_factory=list)
    # The readings of the goal nobody was asked about, the ones a person approved, and the other choices of the draft
    # (contract/reading.py).
    narrowed: list[Narrowed] = Field(default_factory=list)
    approved_readings: list[Narrowed] = Field(default_factory=list)
    assumed: list[str] = Field(default_factory=list)
    unused_fields: list[str] = Field(default_factory=list)  # of a form on the page: no check changes them (contract/unused.py)
    # What a person has to read before merging a run that succeeded, one short line each (crew/to_read.py).
    read_first: list[str] = Field(default_factory=list)
    # Whether the earlier contracts were replayed before the first turn. None: there were none to replay.
    baseline_ran: bool | None = None
    # Why they were not, in the words of what failed (#304); '' when they were, or in an older record.
    baseline_why: str = ""
    # The coding agent's tool calls, over every attempt, that named a path under Contexer's own records (#301).
    records_read: int = 0
    # Seconds of the run's "baseline" and "replays" its checks waited for the app's rate limit (#302).
    limit_waits: dict[str, float] = Field(default_factory=dict)
    # How the pages looked before and after. None: `[look] mode` was off, the run was stopped, or an older record.
    look: LookSummary | None = None


class BrowserUsed(BaseModel):
    """The browser that replayed the checks, as it says of itself: what "proven in a real browser" rests on."""

    name: str
    version: str = ""
    headless: bool = True

    def describe(self) -> str:
        """``Chromium 131.0.6778.33 (headless)``; ``(with a window)`` when it was opened to be watched."""
        named = self.name[:1].upper() + self.name[1:]
        return f"{named} {self.version}".rstrip() + (" (headless)" if self.headless else " (with a window)")


class RunResult(BaseModel):
    """Everything a verification run produced; serialised as ``result.json``."""

    run_id: str
    project_dir: str
    app_url: ShownAddress = ""
    started_at: str
    duration_seconds: float = 0.0
    # Gate mode requires approved contracts; ad-hoc mode (a fresh goal) does not.
    require_approval: bool = True
    contracts: list[ContractOutcome] = Field(default_factory=list)
    decision: GateDecision
    load: BrowserObservation | None = None
    server_log_tail: str = ""
    contexer_version: str = ""
    run_dir: str = ""
    error: str | None = None
    agent_run: AgentRunSummary | None = None
    # Seconds of the replay spent putting the app's data back ([app] reset and [app.data]) and signing in.
    reset_seconds: float = 0.0
    sign_in_seconds: float = 0.0
    # How often the [auth] sign-in was tried for this replay (0: there is none, or the app did not load), and
    # what its last try said when it is why no check ran ('' otherwise; what the steps typed is not in it).
    sign_in_tries: int = 0
    sign_in_failed: str = ""
    # Why no browser could be started, when that is why no check ran ('' otherwise). It says nothing about the app (#429).
    no_browser: str = ""
    # For a run's attempt whose sign-in failed: the files of the change that name the sign-in (#286,
    # graph/facts.py: sign_in_files). Empty: the change touched none, so the failure is not held against it.
    sign_in_touched: list[str] = Field(default_factory=list)
    # The browser the checks were replayed in. None: no check was replayed (the app did not start), or the
    # result was written before 0.11.
    browser: BrowserUsed | None = None
    # The app ran though its install failed (`RunningApp.install_problem`), as a sentence; '' when it did not.
    install_problem: str = ""
    # The checks, as contract/check, that may have saved something in the app's data since it was last put back, in a run also
    # those of its earlier replays (verification/left_data.py: Saves, #537). Empty where an [app] reset puts it back.
    may_have_saved: list[str] = Field(default_factory=list)
    # The checks may have run signed out: `expect` of [auth] cannot tell a refusal from a sign-in (#359), as a sentence; '' when it can.
    sign_in_doubt: str = ""

    def told(self, decision: GateDecision) -> GateDecision:
        """``decision`` with what this result knows and no verdict says, as a caveat: a sign-in that may have been refused, which
        comes first, as a long list is cut, and an install that failed (#360).

        Every decision made from a result's verdicts goes through here, the ones made again later too.
        """
        if self.sign_in_doubt and self.sign_in_doubt not in decision.caveats:
            decision = decision.model_copy(update={"caveats": [self.sign_in_doubt, *decision.caveats]})
        if not self.install_problem or self.install_problem in decision.caveats:
            return decision
        return decision.model_copy(update={"caveats": [*decision.caveats, self.install_problem], "install_unfinished": True})

    def says_what_was_left(self) -> bool:
        """Whether a failed check says that earlier ones may have left data it met (``CheckResult.left_data``)."""
        ran = [r.check_result for o in self.contracts if o.verification is not None for r in o.verification.criteria_results]
        return any(check is not None and check.left_data for check in ran)

    def all_passed(self) -> list[Contract]:
        """The contracts of which every check ran in a browser and passed: nothing is said of one with no check.

        A criterion a model judges is no check and does not hold a contract back. A check that passed only on its
        second replay does where the project counts that as failed.
        """
        flaky = set(self.decision.flaky) if self.decision.flaky_fails else set()
        passed: list[Contract] = []
        for outcome in self.contracts:
            rows = outcome.verification.criteria_results if outcome.verification is not None else []
            held = {r.criterion_id for r in rows if r.proven and r.verdict == "verified"}
            checks = [c.id for c in outcome.contract.criteria if c.check is not None]
            if checks and all(cid in held and f"{outcome.contract.id}/{cid}" not in flaky for cid in checks):
                passed.append(outcome.contract)
        return passed

    def rate_limited(self) -> list[tuple[str, CriterionResult]]:
        """The checks of :meth:`not_checked` that the app's rate limit stopped (HTTP 429 during the replay) (#283)."""
        return [(label, r) for label, r in self.not_checked() if r.check_result is not None and r.check_result.rate_limited]

    def not_checked(self) -> list[tuple[str, CriterionResult]]:
        """The checks the app stopped, as ``contract/check``: by its rate limit (#283) or by ending the session (#290).

        They could not be checked: never a regression, never refuted, and no repair is asked for them. One
        that was already failing before a run (``decision.stale``) is left out, as everywhere else.
        """
        stale = set(self.decision.set_aside)
        return [
            (label, r)
            for outcome in self.contracts
            for r in (outcome.verification.criteria_results if outcome.verification else [])
            if r.proven and r.limited and (label := f"{outcome.contract.id}/{r.criterion_id}") not in stale
        ]
