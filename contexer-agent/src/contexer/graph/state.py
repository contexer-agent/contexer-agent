"""The state of one run on the graph engine.

Everything here is plain data (strings, numbers, lists, dicts), because it is
written to the checkpoint after every node and read back by a later process.
Live objects (the browser, the dev server, the coding agent, the snapshot
repository) are in the run context (``context.py``), never here.
"""

from __future__ import annotations

from typing import Any, TypedDict

# Below any score an attempt that ran can get, above the score of one where the app did not start. An
# attempt kept across a change of the checks gets it: anything that runs replaces it, and nothing that
# does not run can.
CARRIED_SCORE = -(10**5)
UNSCORED = -(10**9)


class _Always(TypedDict):
    """What every state holds from the first node on."""

    run_id: str
    goal: str
    contract_id: str
    intent_id: str
    n: int
    # Attempt number (as a string: checkpoints are JSON) -> snapshot commit. "0" is the project as found.
    snapshots: dict[str, str]
    # The snapshot the work tree holds, or held when the current turn began.
    current: str
    prompt: str


class LoopState(_Always, total=False):
    started_at: str
    # Where the goal's words came from when the person did not type them ("GitHub issue #7"); "" otherwise.
    goal_origin: str

    # -- what done means ------------------------------------------------------------------
    other_ids: list[str]
    # The approved contracts that had never passed when the run began (#319). Absent in an older checkpoint.
    unproven_ids: list[str]
    # The content hash the person approved. "" until they have.
    approved_hash: str
    # sha256 of every file that says what done means, as Contexer last wrote or accepted them.
    guard: dict[str, str]
    # A correction from the person, waiting for the Intent agent.
    correction: str
    # The pages of the app the latest draft was grounded on, as they are said to a person (gate/grounding.py).
    # Empty: drafted from the goal alone. Absent: the Intent agent drafted nothing in this run.
    drafted_from: list[str]
    # What was read of those pages, for the flags on the draft (contract/lint.py). "" when no page was read.
    drafted_seen: str
    # Questions about the reading of the goal that `reading` does not ask again (contract/reading.py): no answer came
    # for it in this run. The reading is shown with the checks. Absent: none.
    readings_left: list[str]
    # Set when a page the goal names was answered with another one (gate/grounding.py: Grounding.warning, .held).
    drafted_warning: str
    drafted_held: bool
    # Corrections that were applied.
    corrections: list[str]
    # Set when a correction arrived after work began: the next prompt restates the whole job.
    restate: str

    # -- the plan for the first turn ---------------------------------------------------------
    # The approved hash the Planner last ran for, and the brief it gave ("" when it gave none).
    planned: str
    brief: str

    # -- the earlier contracts, before the first turn ---------------------------------------
    # The replay of the other approved contracts on the project as it was found: whether it ran, and the
    # checks ("contract/check") that passed and that failed then. Absent until it was taken; taken once.
    # A check that passed here and fails after an attempt is a regression; one that failed here is stale.
    # "never_passed" holds the ones that did not pass of a contract that never did: no promise, so not stale.
    baseline: dict[str, Any]
    # The project's own commands (test, lint, typecheck) as they ended on the project as it was found (#281).
    # Absent until they were run; run once, and [] when the review is off or the project has none. One that
    # failed here and fails in the review is a note for the person, never a repair turn.
    baseline_commands: list[dict[str, Any]]
    # How the project looked as it was found (graph/look.py): whether a page was measured ("ran"), why not each ("why"),
    # and whether it held no page at all ("new_app"). The measurement is in baseline/look.json. Absent: [look] mode is
    # off, or an older checkpoint, which never measures it later: by then the files are not as they were found.
    look_before: dict[str, Any]

    # Whether the project was files that are served as they are when it was found, and what served in it all the same
    # (appserver/app.py: _Source.were_files). None: they were not. Absent in an older checkpoint, which is read as None.
    were_files: list[str] | None

    # -- the attempts ---------------------------------------------------------------------
    attempts: list[dict[str, Any]]
    best: int | None
    best_score: int
    session_id: str | None
    # What each coding-agent session had used by its last turn, in the agent's own count (USD for Claude Code,
    # tokens for Codex): a resumed run's new adapter starts from it, so its first turn is charged what it added.
    # For Codex the parts of the count are here too, under "<thread>#input" and the like (SessionTotals.turn_counts).
    session_totals: dict[str, float]
    fresh: bool
    # What a lean run turned off in its coding agent, as names (agents/lean.py: Lean.as_json). None or absent:
    # the run was not lean. A resume gives the agent the same set, whatever is asked for then.
    lean: dict[str, Any] | None
    last_signatures: list[str]
    # Checks that failed in exactly the same way as in the attempt before, per attempt.
    repeats: dict[str, list[str]]
    # The attempt the files were put back to after the latest attempt, if they were.
    reverted_from: int | None
    # Repair attempts in a row, up to the latest, that did not raise the best score.
    stalled: int
    # The first attempt of the second coding model ([agent] escalate_model). Absent or None: the run is on the first.
    escalated_at: int | None
    # The coding agent's last turn, between `coder_turn` and `guard_snapshot`.
    turn: dict[str, Any]
    # When that turn ended, by the clock (time.time), and how many seconds its session had waited when it
    # began (None: the turn started a session). A provider's cache lives for minutes: `facts.py: session_cost`.
    turn_ended: float
    turn_idle: float | None
    # The commands turns were stopped in because they did not end (#324), masked and cut, the last ones: every
    # prompt after that names them once.
    stopped_commands: list[str]
    # The attempt whose turn was stopped in a command before it changed a file: there is nothing to check, and
    # `guard_snapshot` leads back to `coder_turn`, which uses no repair round (`Attempt.hung`, #434).
    go_on_after: int
    changed: list[str]
    # Files no snapshot holds that changed during a coding turn, over the whole run (checkpoint/outside.py).
    outside_changes: list[str]
    put_back: list[str]  # secret files a turn deleted, put back before the checks (kept_secrets.py)
    app_error: str | None
    # A dependency file changed and the install it asks for has not worked yet: a resume makes it (#360). Absent: none is due.
    needs_install: bool
    # The [auth] sign-in worked on the project as it was found, before the first turn. Absent: there is no
    # [auth], the app did not start then, or the run began before this was kept. A sign-in that fails after
    # a turn is tried again, and may be "could not be checked", only when this is set (#286).
    signed_in_before: bool

    # -- deciding what is next ------------------------------------------------------------
    move: str
    decisions: list[dict[str, Any]]
    asked: int
    answer: str
    # The Diagnoser's leads so far: the attempt each was written after -> its cause, its instruction, and
    # where it said the cause is ("found": code, not_in_code, check, unknown).
    leads: dict[str, dict[str, str]]
    # Checks a rule doubted, by their steps alone (doubt.py): "contract/check" -> the fact and the attempt it
    # was first seen in. No coding turn is spent on one; the end of the run says each.
    doubted: dict[str, dict[str, Any]]
    # The attempt whose failing checks passed, or failed for another reason, when they were replayed because the
    # Diagnoser found no cause in the code: `diagnose` leads back to `score` for it. None or absent otherwise.
    score_again: int | None
    # What stood before attempt "n" was scored first ("best", "best_score", "stalled", "last_signatures"), so that
    # scoring it again counts nothing twice.
    before_score: dict[str, Any]
    # The failing checks of attempt "n" that were replayed before a repair (graph/replays.py, #353): "checks", which
    # an attempt does once each; "said", what came of it, for the repair prompt; "again", the failures such a replay
    # ended with (`_failure_keys`): a check that fails as one of them in a later attempt is not replayed for it; and
    # "left", every check of the run whose failure went away on data nobody had put back, for the caveat. One that a
    # person corrects or removes is taken out of it. "told" holds what "said" is made of (replays.py: _told).
    replayed: dict[str, Any] | None
    # The earlier checks that passed before the first turn, failed after a turn, and were asked about on the code as it
    # was found (graph/found_code.py, #370), each once in a run: "contract/check" -> the attempt it was asked in ("n"),
    # what "came" of it, the "failure" it was asked about, and of one that failed there too: that failure ("there") and
    # its evidence ("saw"). An attempt that fails the check as that code did is not charged for it (facts.py:
    # _fails_as_found).
    asked_as_found: dict[str, dict[str, Any]]
    # The rows of the pages that checks of an approved contract are about, read before the first turn, as the lines of
    # pagefacts.py (graph/untouched_rows.py, #404). Checks drafted in this run have ``drafted_seen``. '': nothing was read.
    page_before: str
    # The earlier checks that were failing before the first turn and that an earlier run could not judge -> that run
    # (graph/baseline_reuse.py: not_judged_since). "Already failing before this change" is not all that is known of them.
    not_judged_since: dict[str, str]
    # How often the checks the app stopped were replayed once more before the run ended on them (nodes.py:
    # NOT_CHECKED_REPLAYS). Absent: never.
    not_checked_replays: int

    # -- the review of a passing attempt ---------------------------------------------------
    # The notes of the latest review, and the attempt it read.
    review: list[dict[str, Any]]
    reviewed: int
    # The project's own commands as that review ran them (how each ended, its seconds, its time limit).
    review_commands: list[dict[str, Any]]
    # How many repairs a review has asked for (at most one), and the passing attempt it asked on.
    review_repairs: int
    # The notes that repair was asked for which stand on a test a model wrote: settled by the review after it.
    review_proofs: list[dict[str, Any]]
    review_passed: int | None
    # The notes of a model in that repair turn (crew/model_notes.py): its attempt, what the coding agent was asked, and
    # whether the review finished reading the code again after it. Empty: no such note was in it.
    note_repair: dict[str, Any]
    # The one note of the run a browser check was drafted for, with the check and what the replay saw
    # (crew/review_check.py). Absent: none was. The review after the repair replays it and drafts no other.
    review_check: dict[str, Any]
    # The fields of the form that no check changes and code has tried, as lines for a person (graph/other_fields.py).
    tried_fields: list[str]
    # What the form the checks open has no field for, as a sentence (contract/leftout.py, #509), and the lines of #409 for the
    # fields it says nothing of. `compared_on` is the attempt they are of: of another one the contract's own lines stand.
    no_field: str
    unused_now: list[str]
    compared_on: int
    # Those of them that lost what was typed into them: the look after the repair has to say what became of each.
    lost_fields: list[str]
    # What the double click on a save button sent (graph/double_press.py): `check`, `button`, whether `twice`, and what the
    # page then `shows`. Empty: nothing known.
    double_press: dict[str, Any]
    # The attempt whose pass stands when a later one was undone.
    accepted: int | None

    # -- accounting -------------------------------------------------------------------------
    agents: list[dict[str, Any]]
    cost_usd: float
    elapsed: float
    # Seconds spent so far in each phase of the work: "baseline", "turns", "replays", "review" (facts.py: PHASES).
    phases: dict[str, float]
    # Seconds of "baseline" and "replays" spent waiting for the app's rate limit, and the pause between checks
    # the run learned from a 429: a resumed run paces its checks from it (#302, verification/runner.py: LimitMemory).
    limit_waits: dict[str, float]
    check_pace: float

    # -- the end ----------------------------------------------------------------------------
    terminal: str
    reason: str
