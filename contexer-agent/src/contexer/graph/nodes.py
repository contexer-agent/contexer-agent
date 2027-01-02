"""The nodes of the loop. Each does one thing and returns the part of the state it changed.

A node may be run again from its start: when a run is resumed after its
process died, and (for the two that wait for a person) when the answer
arrives. So a node writes to the state only by returning, and the work tree
is reset to the last snapshot before a resumed node runs. A coding turn that
was cut off is the one thing a resumed node goes on with (``cut_off.py``).

Who decides what:

* ``intent``, ``plan``, ``triage`` and ``diagnose`` ask a model, when one
  is configured. Without one they do nothing, apply fixed rules, or leave
  the prompt as code wrote it.
* ``baseline``, ``guard_snapshot``, ``score`` and ``finalize`` ask nobody.
  Which earlier checks were already failing, tampering, the score, the revert
  to the best attempt and the final outcome are code.
"""

from __future__ import annotations

import asyncio
import copy
import json
import time
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

from langgraph.types import interrupt

from contexer.agents.base import AgentTurn, quoted_command
from contexer.appserver import AppStartError, RunningApp, ServiceStartError, open_app
from contexer.appserver.app import installs_first, is_files
from contexer.appserver.reset import data_changed_line, data_files, starting_data
from contexer.checkpoint.outside import changed as changed_outside
from contexer.checkpoint.outside import fingerprint, ignored_files, is_database, outside_line
from contexer.checkpoint.shadow import SnapshotError
from contexer.config.project import (
    CONFIG_FILE,
    AppSettings,
    AuthSettings,
    ProjectConfigError,
    advice_in,
    dependency_lookup,
    double_click,
    for_an_agent,
    held_back,
    load_project_config,
    prove_notes,
    repair_notes,
    then_say,
)
from contexer.contract import Contract
from contexer.contract.coverage import observes_nothing
from contexer.contract.kinds import cannot_pass, in_short
from contexer.contract.leftout import compare
from contexer.contract.lint import approval_flags, flagged_lines
from contexer.contract.models import Unobservable, cannot_observe, unchecked_line, unobservable_line
from contexer.contract.otherfields import look as opens_it
from contexer.contract.otherfields import way_in
from contexer.contract.reading import Narrowed, smaller_choices, taken_out_line
from contexer.contract.store import open_readings, settled_readings
from contexer.contract.unproven import drop_replaced, not_a_promise_line, note_approval, note_passed, now_earlier_line
from contexer.contract.unused import unused_lines
from contexer.controller.models import Attempt
from contexer.controller.prompts import (
    failure_report,
    go_on_prompt,
    implement_prompt,
    masked_for_agent,
    must_keep,
    port_held,
    repair_prompt,
    restated_prompt,
    restyle_brief,
    stopped_commands_note,
    with_brief,
)
from contexer.controller.shared import (
    DEPENDENCY_FILES,
    check_count,
    kept_over,
    score,
    sig_label,
    signatures,
    turn_line,
    write_run_evidence,
)
from contexer.crew.diagnoser import DEFAULT_MAX_STEPS as DEFAULT_DIAGNOSER_STEPS
from contexer.crew.diagnoser import brief_section, diagnose, doubt_line, lead_names, tried_for_fresh_session
from contexer.crew.intent import DEFAULT_MAX_STEPS as DEFAULT_INTENT_STEPS
from contexer.crew.intent import run_intent
from contexer.crew.model_notes import (
    as_asked,
    broke_a_command,
    left_standing,
    may_ask,
    new_facts,
    notes_repair_prompt,
    out_of_bounds,
)
from contexer.crew.planner import DEFAULT_MAX_STEPS as DEFAULT_PLANNER_STEPS
from contexer.crew.planner import plan_task, task_brief_section
from contexer.crew.proofs import PROOF_TIMEOUT
from contexer.crew.proofs import write as write_proof
from contexer.crew.review_check import (
    DEFAULT_CHECKER_STEPS,
    prove_in_browser,
    record,
    refuted_line,
    replay_again,
    verdict,
)
from contexer.crew.review_check import FILE as REVIEW_CHECK_FILE
from contexer.crew.review_check import FOLDER as REVIEW_CHECK_FOLDER
from contexer.crew.reviewer import (
    DEFAULT_REVIEW_STEPS,
    CommandRun,
    ProjectCommand,
    ReviewNote,
    blocking_notes,
    check_kept_tests,
    command_caveats,
    commands_before,
    contradicted,
    disputed,
    failing_before_line,
    holding_notes,
    is_test_path,
    name_agents_files,
    proven_notes,
    restyle_repair_prompt,
    review,
    review_repair_prompt,
    settle_proofs,
    sign_in_repair_notes,
)
from contexer.crew.session_cost import session_choice
from contexer.crew.to_read import RepairTurn, taken_out, to_read
from contexer.crew.transcript import Masker
from contexer.crew.triage import DEFAULT_MAX_STEPS as DEFAULT_TRIAGE_STEPS
from contexer.crew.triage import MOVE_LABELS, AttemptView, Situation, TriageDecision, legal_moves, triage
from contexer.crew.untrusted import quoted_goal
from contexer.evidence.rundir import PROMPT_FILE, RunDir, write_whole
from contexer.gate.decision import renamed_controls
from contexer.gate.grounding import Grounding, read_goal_pages
from contexer.gate.models import AskedNote, GateDecision, NoteRepair, RunResult, records_read_line
from contexer.gate.session import SIGN_IN_TRIES, VerificationSession
from contexer.graph.baseline_reuse import baseline_key, find_reusable, keep_for_reuse, not_judged_since
from contexer.graph.context import CutOffTurn, RunContext
from contexer.graph.cut_off import TurnSession, continue_turn, continued_prompt, forget_turn, say_put_back
from contexer.graph.double_press import FOLDER as DOUBLE_PRESS_FOLDER
from contexer.graph.double_press import (
    LEAST_SECONDS,
    Reopened,
    SentAgain,
    Shows,
    compared,
    not_known_note,
    sent_again,
    shown_button,
    to_press,
    twice_note,
)
from contexer.graph.doubt import agent_doubt_lines, only_doubted, rule_doubt_line, set_aside, turn_doubts, with_doubts
from contexer.graph.endings import _outcome
from contexer.graph.facts import (
    BASELINE_DIR,
    MAX_HUNG_TURNS,
    _attempts,
    _caveats,
    _check_rows,
    _contract,
    _contracts,
    _criteria,
    _dump,
    _failures,
    _others_failing,
    _passing,
    _regressions,
    _saved_checks,
    _stale,
    _tried,
    _unjudged,
    _used,
    already_failing_line,
    baseline_causes,
    baseline_checks,
    check_labels,
    checked,
    checked_before,
    could_not_sign_in,
    doubted_check,
    escalation_due,
    hung_turns,
    kept_services_line,
    kept_words,
    left_unjudged,
    never_seen,
    no_baseline_line,
    no_browser_line,
    no_check_ran,
    only_a_database_line,
    only_not_checked,
    port_taken,
    port_taken_line,
    proved_more_line,
    repair_not_checked,
    repeated_line,
    same_failure_line,
    session_cost,
    sign_in_files,
    sign_in_repairs,
    take_up,
    with_phase,
    with_wait,
)
from contexer.graph.found_code import ask_the_found_code
from contexer.graph.kept_secrets import (
    changed_inside,
    changed_since_the_start,
    drop_when_as_before,
    keep_before_the_first_turn,
    named,
    put_back_at_the_end,
    put_back_missing,
)
from contexer.graph.look import (
    before_first_turn,
    look_at_the_rest,
    look_notes,
    look_summary,
    measured,
    spent_on_advice,
    undo_advised_repair,
    with_style,
)
from contexer.graph.other_fields import (
    cleared_note,
    lost_line,
    lost_note,
    names_of,
    not_put_back_note,
    replays,
    tried_lines,
    try_other_fields,
    unsettled_note,
)
from contexer.graph.out_of_sight import out_of_sight_notes
from contexer.graph.replays import (
    _NOT_STARTED,
    _carried_from_baseline,
    _decide_again,
    _decided,
    _flaky_on_the_same_files,
    _left_as_corrected,
    _log_size,
    _put_back,
    _replay_before_repair,
    _replay_not_checked,
    _replay_stale_once,
    _replay_without_a_cause,
    _restart,
    _sign_in_scale,
    _what_changed,
    _with_what_was_left,
    _without,
    began_on_left_data,
    only_such_passes,
)
from contexer.graph.restyle import (
    at_the_end,
    for_the_repair,
    measure_whatever_is_set,
    refused,
    restyle_of,
    still_open,
    taken_as_said,
    what_became_of_it,
    without_what_is_open,
    worse_after_repair,
)
from contexer.graph.routing import settle
from contexer.graph.state import CARRIED_SCORE, UNSCORED, LoopState
from contexer.graph.turn_events import TurnEvents
from contexer.graph.untouched_rows import (
    doubt_what_it_always_said,
    doubt_what_was_there_several_times,
    read_before_the_change,
)
from contexer.intent.store import IntentError, IntentSpec
from contexer.llm.chat import model_failed
from contexer.oneline import one_line
from contexer.verification.checks import Check, CheckResult
from contexer.verification.formfields import form_as_built
from contexer.verification.models import AcceptanceCriterion
from contexer.verification.runner import BeforeStep, CheckRunner, Judged, ReplayProgress
from contexer.verification.twice import TwoPresses
from contexer.verification.verifier import Verifier

Node = Callable[[LoopState], Awaitable[dict[str, Any]]]
# The folder of the run the replays of the other fields of a form leave their pictures in (#446).
OTHER_FIELDS_FOLDER = "other-fields"
# A review may ask the coding agent for one more turn on work that passed, and no more.
MAX_REVIEW_REPAIRS = 1
_AGENT_SAYS = 500  # characters of what the coding agent answered to a model's notes, in the record of the run
# How often a run replays the checks the app stopped (a 429, signed out) once more before it ends as needs
# human on them (#292). It waits what the app asked for first, when [checks] rate_limit_wait allows it (#293).
NOT_CHECKED_REPLAYS = 1

# How many commands that did not end (#324) a prompt names: the last ones.
MAX_STOPPED_COMMANDS = 3


def make_nodes(ctx: RunContext) -> dict[str, Node]:
    """The nodes, bound to one run's live objects."""
    # Attempt -> the fingerprint of what no snapshot holds, taken as its turn began (checkpoint/outside.py). Live,
    # not state: a turn resumed in another process has none, and its changes there are not compared.
    before_turn: dict[int, dict[str, str]] = {}

    # -- intent: what should be true -----------------------------------------------------

    async def intent(state: LoopState) -> dict[str, Any]:
        correction = (state.get("correction") or "").strip()
        contract_id = state.get("contract_id") or ""
        existing = _stored_contract(ctx, contract_id)
        if said := taken_as_said(ctx, state, existing, correction):
            return said
        if existing is not None and not correction:
            return {}  # a contract was given; nothing to draft
        intent_model = ctx.model_for("intent")
        if intent_model is None:
            return {"terminal": "needs_human", "reason": "No model is configured to draft checks from the goal."}

        data_is_back = not ctx.reset_checked  # it is put back in the next line, once in a run
        cannot_sign_in = await _before_spending_problem(ctx)
        if cannot_sign_in:
            return {"terminal": "needs_human", "reason": cannot_sign_in}
        goal = state.get("goal") or (existing.goal if existing else "")
        intent_id = state.get("intent_id") or ""
        try:
            stored = ctx.intents.load(intent_id) if intent_id and ctx.intents.exists(intent_id) else ctx.intents.find(goal)
            spec = stored or IntentSpec(id=ctx.intents.id_for(goal), goal=goal.strip())
            old_file = ctx.intents.old_file_line(goal) if stored is None else ""
            known = _saved_checks(existing) if existing is not None else ctx.intents.load_checks(spec.id)
        except IntentError as exc:  # a person's file, and before a model is paid: no fault of Contexer's
            return {"terminal": "needs_human", "reason": f"{exc}. To go on, {exc.next_step}"}
        if old_file:
            ctx.event("strategy", old_file)
        held = _held_readings(existing)
        ctx.event("phase-quiet", "Redrafting the checks for your correction" if correction else "Drafting checks from the goal", **_crew(ctx, "intent"))
        start_data, data_names = _start_data(ctx)
        grounding = await _grounding(ctx, goal, data_is_back=data_is_back)
        if grounding.sign_in is not None and not ctx.settings.signed_out:
            behind = grounding.sign_in
            told = f"\n\n{behind.example}" if behind.example else ""
            return {"terminal": "needs_human", "reason": f"{_nothing_spent(behind.why)} Next: {behind.advice}{told}"}
        result = await run_intent(
            goal,
            intent_model,
            stored=spec,
            existing_checks=known,
            correction=correction or None,
            narrowed=list(held),
            repo_summary=ctx.repo.format_summary() if ctx.repo is not None else "",
            ui_snapshot=grounding.ui_snapshot,
            assume=True,  # nothing is asked here: `reading` asks what narrows the goal, the rest is shown with the checks
            run_dir=ctx.run.path,
            budget=ctx.budget,
            max_steps=_steps(ctx, "intent", DEFAULT_INTENT_STEPS),
            origin=(existing.origin if existing is not None else "") or state.get("goal_origin", ""),
            sources=ctx.sources(state, ("issue",)),
            secrets=ctx.secrets(),
            start_data=start_data,
            data_names=data_names,
        )
        ctx.intents.save(result.spec)
        ctx.intents.save_checks(result.spec.id, result.checks)
        updates: dict[str, Any] = {
            "intent_id": result.spec.id,
            "correction": "",
            "agents": _used(state, "intent", result, _cost(ctx, result)),
            # Said above the checks when they are shown for approval: a grounded draft is told from a blind one.
            "drafted_from": list(grounding.pages),
            "drafted_seen": grounding.ui_snapshot,
            "drafted_warning": grounding.warning,
            "drafted_held": grounding.held,
        }
        if result.status != "ok":
            ctx.event("strategy", f"The Intent agent did not finish ({result.error or result.status}); the checks are as they were.")
        if result.taken_out:  # said here, where they left the intent file, and so above the checks when they are shown again
            ctx.event("strategy", taken_out_line(result.taken_out))
        criteria = _criteria(result.checks, existing)
        # What an earlier draft set aside stays on the list until a check is written for it.
        described = {c.description for c in criteria}
        set_aside = [*(existing.unobservable if existing is not None else []), *result.unobservable]
        unobservable = [Unobservable(description=d) for d in dict.fromkeys(u.description for u in set_aside) if d not in described]
        if unobservable and observes_nothing(c.check for c in criteria):
            # Before approval: a checklist of page loads under these descriptions is not offered to anybody.
            parts = [u.description for u in unobservable]
            updates.update(guard=ctx.recapture_guard(), terminal="needs_human", reason=_no_check_tests_the_goal(ctx, parts, state))
            return updates
        if existing is None and not any(c.check for c in criteria):
            reason = (
                "The Intent agent drafted no check that can be executed, so nothing says what done means. "
                "Write the goal more concretely, or write a contract by hand."
            )
            if result.status == "model_error":
                # The model was never heard from (not running, a wrong address, a refused key): rewriting the goal
                # would change nothing, so the reason names the model and where it is.
                reason = f"No check was drafted, and the goal is not why. {model_failed(intent_model, result.error)}"
            updates.update(guard=ctx.recapture_guard(), terminal="needs_human", reason=reason)
            return updates

        if existing is None:
            contract = Contract(
                id=contract_id or ctx.store.unique_id(goal),
                goal=goal.strip(),
                summary="Drafted by the Intent agent from the goal.",
                criteria=criteria,
                source="llm",
                origin=state.get("goal_origin", ""),
                unchecked=result.unchecked,
                unobservable=unobservable,
                narrowed=result.narrowed,
                unused_fields=result.unused_fields,
            )
        else:
            contract = existing.model_copy(
                update={
                    "criteria": criteria,
                    "unchecked": result.unchecked,
                    "unobservable": unobservable,
                    "narrowed": result.narrowed,
                    "unused_fields": result.unused_fields,
                }
            )
            # Compared with every reading as the contract holds it: an approved one is told as chosen, and one that a
            # draft closed before a person approved is told no more. Neither is a change.
            as_held = contract.model_copy(update={"narrowed": [held.get(reading, reading) for reading in result.narrowed]})
            if as_held.content_hash() == existing.model_copy(update={"narrowed": list(held.values())}).content_hash():
                contract = existing
        if existing is None or contract.content_hash() != existing.content_hash():
            ctx.store.save(contract)  # a changed contract is not approved any more: its hash differs
            if existing is not None:
                updates.update(_left_as_corrected(state, existing, contract))
                if correction and (changed := _what_changed(existing, contract)):
                    ctx.event("strategy", f"Of the checks, the correction {changed}")
        elif correction:
            ctx.event("strategy", "The correction changed no check; the approved checks stand.")
        if correction:
            updates["corrections"] = [*state.get("corrections", []), correction]
            updates["restate"] = correction
        updates.update(contract_id=contract.id, guard=ctx.recapture_guard())
        return updates

    # -- reading: a person says which reading of the goal is meant, before they see the checks -----

    async def reading(state: LoopState) -> dict[str, Any]:
        contract = _stored_contract(ctx, state["contract_id"])
        if contract is None or contract.status == "approved" or not ctx.can_ask:
            return {}  # nobody to ask: the reading is named with the checks and in the result
        unanswered = state.get("readings_left", [])
        open_still = [r for r in contract.narrowed if r.can_be_asked and r.question not in unanswered]
        if not open_still:
            return {}
        answer = interrupt(
            {"kind": "reading", "contract_id": contract.id, "goal": contract.goal, "readings": [r.model_dump() for r in open_still]}
        )
        answer = answer if isinstance(answer, dict) else {}
        typed = str(answer.get("correction") or "").strip()
        if typed:  # `--resume --correct`: the correction is drafted from first, and what it leaves open is asked then
            return {"correction": typed}
        answers = [str(said) for said in answer.get("answers") or []]
        lines: dict[str, str] = {}  # the assumption line of each reading that was answered -> the one that stands now
        stand: dict[Narrowed, Narrowed | None] = {}  # and the reading itself: chosen, or None once a correction replaces it
        corrections: list[str] = []
        for asked, said in zip(open_still, answers, strict=False):
            correction = asked.answered(said)
            corrections += [correction] if correction else []
            lines[asked.assumption()] = "" if correction else asked.chosen_line()
            stand[asked] = None if correction else asked.model_copy(update={"chosen": True})
        # What no answer came for (a caller that answers nothing) is nobody's choice: it stays open, and is not asked again.
        left = [r.question for r in open_still if r not in stand]
        updates: dict[str, Any] = {"readings_left": [*unanswered, *left], "correction": " ".join(corrections)}
        if stand:
            now = [stand.get(reading, reading) for reading in contract.narrowed]
            ctx.store.save(contract.model_copy(update={"narrowed": [reading for reading in now if reading is not None]}))
            if state.get("intent_id") and ctx.intents.exists(state["intent_id"]):
                spec = ctx.intents.load(state["intent_id"])
                kept = [lines.get(line, line) for line in spec.assumptions]
                ctx.intents.save(spec.model_copy(update={"assumptions": [line for line in kept if line]}))
            updates["guard"] = ctx.recapture_guard()
        return updates

    # -- approve: a person says these checks are what done means ---------------------------

    async def approve(state: LoopState) -> dict[str, Any]:
        contract = _stored_contract(ctx, state["contract_id"])
        if contract is None:
            return {"terminal": "needs_human", "reason": f"Contract '{state['contract_id']}' is not in the project any more."}
        if contract.nothing_tests_the_goal():
            # A contract written by hand, or approved before hollow checks were refused: the same rule, before any turn.
            return {"terminal": "needs_human", "reason": _no_check_tests_the_goal(ctx, contract.unobservable_lines(), state)}
        if contract.status == "approved" and (fits := contract.why_it_fits_every_goal(ctx.settings.judged_policy)):
            return {"terminal": "needs_human", "reason": _the_same_for_any_goal(ctx, contract, fits, state)}
        restate = state.get("restate") or ""
        if contract.status == "approved" and contract.content_hash() == state.get("approved_hash"):
            ctx.contract = contract
            if not restate:
                return {}
            note_approval(ctx.project, contract, ctx.intents.digest(contract.goal))  # these checks stand for the corrected intent
            corrected: dict[str, Any] = {"prompt": _job_prompt(ctx, contract, state, restate), "fresh": True, "restate": ""}
            passed = state.get("review_passed")
            if passed is not None:
                # The turn that follows is for what the person said, not the repair the review asked for: it is not undone
                # as that one would be. The attempt that passed is kept like any other, by its score.
                scores = [a.score for a in _attempts(state) if a.n == passed]
                corrected.update(review_passed=None, accepted=None, review_repairs=0, review_proofs=[], note_repair={}, double_press={}, best_score=max(scores, default=CARRIED_SCORE))
            return corrected

        spec = ctx.intents.load(state["intent_id"]) if state.get("intent_id") and ctx.intents.exists(state["intent_id"]) else None
        answer = interrupt(
            {
                "kind": "approve",
                "contract_id": contract.id,
                "goal": contract.goal,
                # Each check that may pass whatever the code does has a `flag:` line under it (contract/lint.py).
                "checks": flagged_lines(contract, state.get("drafted_seen")),
                "flagged": in_short(contract, state.get("drafted_seen")).model_dump(),
                # Beside the checks, apart from the other assumptions: approving them approves this reading of the goal.
                "narrowed": [r.model_dump() for r in contract.narrowed],
                # The fields of a form on the page that no check changes, one sentence for a form (#409).
                "unused_fields": contract.unused_lines(),
                "assumptions": smaller_choices(spec.assumptions, contract.narrowed) if spec else [],
                # What the goal states in quotes and no check expects; code compared the two texts.
                "unchecked": contract.unchecked_lines(),
                # Parts of the goal that are not checks: a check drafted for each observed nothing of it.
                "not_checked": contract.unobservable_lines(),
                # All they show is that the page loads, or says a word of the goal: it can be the whole goal, and only a person knows.
                "shows_little": contract.what_little_it_shows(),
                # Said when nothing could be started: these checks were drafted from the goal alone.
                "no_app": _no_app_note(ctx),
                # The pages the Intent agent was given; [] when it saw none; None when it drafted nothing here.
                "drafted_from": state.get("drafted_from"),
                # A page the goal names was answered with another one, and whether --yes may approve all the same.
                "drafted_warning": state.get("drafted_warning", ""),
                "drafted_held": state.get("drafted_held", False),
                "source": contract.source,
                # True when checks that were approved before have changed since.
                "changed": bool(state.get("approved_hash") or state.get("corrections")),
            }
        )
        answer = answer if isinstance(answer, dict) else {}
        typed = str(answer.get("correction") or "").strip()
        if typed:
            return {"correction": typed}
        if answer.get("approve") is not True:
            why = str(answer.get("why") or "") or "The checks were not approved, so nothing was built against them."
            return {"terminal": "needs_human", "reason": why}

        shown = _stored_contract(ctx, contract.id) or contract  # as the person left it: they may have edited it before the yes
        if fits := shown.why_it_fits_every_goal(ctx.settings.judged_policy):
            return {"guard": ctx.recapture_guard(), "terminal": "needs_human", "reason": _the_same_for_any_goal(ctx, shown, fits, state)}
        approved = ctx.store.approve(contract.id, by=str(answer.get("by") or "") or None)
        ctx.contract = approved
        ctx.event("approved", f"Approved {approved.id}")
        for line in drop_replaced(ctx.store, approved):  # before the guard is taken again below
            ctx.event("strategy", line)
        # One that was replaced is no promise any more, also not the part of it the baseline found working.
        replaced = {cid for cid in state.get("unproven_ids") or [] if not ctx.store.exists(cid)}
        ctx.others = [c for c in ctx.others if c.id not in replaced]
        ctx.unbuilt = [c for c in ctx.unbuilt if c.id not in replaced]
        updates: dict[str, Any] = {"approved_hash": approved.content_hash(), "guard": ctx.recapture_guard(), "restate": ""}
        updates["prompt"] = _job_prompt(ctx, approved, state, restate)
        if state.get("n", 0) == 0:
            return updates
        # The checks changed after work began. Scores under the old checks say nothing about the new ones:
        # the files that are there stay the fallback, and any attempt that runs under the new checks beats it.
        current = state.get("current")
        held = next((int(n) for n, snap in state.get("snapshots", {}).items() if snap == current and int(n) > 0), None)
        updates.update(
            fresh=True,
            best=held,
            best_score=CARRIED_SCORE if held is not None else UNSCORED,
            last_signatures=[],
            stalled=0,  # repairs that did not help under the old checks say nothing about the model under these
            # A pass under the old checks is not a pass under these. The review's set-aside pass is dropped
            # with it, or a later attempt that fails the new checks would be undone back to "passed".
            review_passed=None,
            accepted=None,
            review_repairs=0,
            review_proofs=[],
            note_repair={},
            double_press={},
        )
        return updates

    # -- plan: a brief for the first turn, from reading the project -------------------------

    async def plan(state: LoopState) -> dict[str, Any]:
        planner_model = ctx.model_for("planner")
        if not ctx.settings.plan or planner_model is None or (ctx.budget is not None and ctx.budget.exhausted()):
            return {}  # the instruction goes out as code wrote it
        if restyle_of(ctx.contract) is not None:
            return {}  # the checks pass already, so a plan for them is a plan to do nothing: the approved list is the plan
        approved = state.get("approved_hash") or ""
        updates: dict[str, Any] = {}
        if state.get("planned") == approved:
            # A correction that changed no check came back here: the brief for these checks is already paid for.
            brief = state.get("brief", "")
        else:
            cannot_sign_in = await _before_spending_problem(ctx)  # before a model is paid for a run that cannot check anything
            if cannot_sign_in:
                return {"terminal": "needs_human", "reason": cannot_sign_in}
            ctx.event("phase-quiet", "Reading the project to plan the work", **_crew(ctx, "planner"))
            found = await plan_task(
                _contract(ctx),
                planner_model,
                ctx.project,
                others=ctx.others,
                repo_summary=ctx.repo.format_summary() if ctx.repo is not None else "",
                sources=ctx.sources(state),
                run_dir=ctx.run.path,
                budget=ctx.budget,
                max_steps=_steps(ctx, "planner", DEFAULT_PLANNER_STEPS),
                secrets=ctx.secrets(),
            )
            if found.status != "ok":
                ctx.event("strategy", f"The Planner did not finish ({found.error or found.status}); the instruction is sent without a brief.")
            brief = task_brief_section(found.brief)
            updates.update(
                planned=approved,
                brief=brief,
                agents=_used(state, "planner", found, _cost(ctx, found)),
            )
        if brief and not state["prompt"].endswith(brief):
            updates["prompt"] = with_brief(state["prompt"], brief)
        return updates

    # -- baseline: which earlier checks hold on the project as it was found -------------------

    async def baseline(state: LoopState) -> dict[str, Any]:
        # With how the pages look measured beside it (graph/look.py).
        updates = await before_first_turn(ctx, state, earlier_checks, _before_spending_problem, _start_to_look)
        updates.update(refused(ctx, state, updates))  # with nothing to remove, or no page to measure it on
        found = updates.get("baseline") or {}
        # Those of a contract that never passed too (#319): one of them may have passed before an earlier run all the same.
        failing = [*found.get("failing", []), *found.get("never_passed", [])]
        if failing and (since := not_judged_since(ctx.project, failing, ctx.run.run_id)):
            # "Already failing before this change" is true of them and not all that is known (#370).
            updates["not_judged_since"] = since
            for run in sorted(set(since.values())):
                labels = sorted(label for label, of in since.items() if of == run)
                ctx.event(
                    "strategy",
                    f"{', '.join(labels)} {'is' if len(labels) == 1 else 'are'} not judged since run {run}: {'it' if len(labels) == 1 else 'they'} passed "
                    "before that run and failed after it, and nobody could tell whether its change is why. Look at what that run changed.",
                )
        if not updates.get("terminal"):
            # What the page says of rows a check does not touch, while no turn has changed it or its data (#404).
            updates.update(await read_before_the_change(ctx, state, lambda: _start_app(ctx, [])))
        if not updates.get("terminal") and state.get("baseline_commands") is None:
            # The project's own commands, on the same files: what fails here is not the change's to fix (#281).
            updates.update(baseline_commands=_commands_before(ctx, state), elapsed=ctx.elapsed())
        return updates

    async def earlier_checks(state: LoopState) -> dict[str, Any]:
        if state.get("baseline") is not None or not (ctx.others or ctx.unbuilt):
            return {}  # taken once in a run; with no earlier contract there is nothing to replay
        cannot_start = await _before_spending_problem(ctx)
        if cannot_start:
            return {"terminal": "needs_human", "reason": cannot_start}
        # The contracts that never passed are replayed with the earlier ones: what passes is guarded too (#319). One
        # that starts from data this project does not define would keep every check from being replayed.
        needs = VerificationSession(ctx.project, ctx.run, config=ctx.config())
        cannot = {c.id: why for c in ctx.unbuilt if (why := needs.undefined_data([c])) is not None}
        contracts = [*ctx.others, *(c for c in ctx.unbuilt if c.id not in cannot)]
        # What passed on these very files in an earlier run is not replayed (#261, graph/baseline_reuse.py).
        key = baseline_key(ctx.project, contracts, _config_as_kept(ctx))
        earlier = find_reusable(ctx.project, key[0], ctx.run.run_id) if key is not None else None
        ours = {f"{c.id}/{criterion.id}" for c in contracts for criterion in c.criteria}
        reused = sorted(ours & set(earlier.passed)) if earlier is not None else []
        to_replay = _without(contracts, set(reused)) if reused else contracts
        if earlier is not None and reused:
            one = len(reused) == 1
            ctx.event(
                "strategy",
                f"{len(reused)} earlier check{'' if one else 's'} passed on this commit ({earlier.commit[:8]}) in run {earlier.run}, with the "
                f"same contracts and contexer.toml: {'it is' if one else 'they are'} not replayed before the first turn. "
                f"{'It counts' if one else 'They count'} against this change if {'it fails' if one else 'they fail'} after it.",
                reused=len(reused),
                reused_from=earlier.run,
            )
        count = check_count(to_replay)
        if count:
            ctx.event(
                "phase-quiet",
                f"Replaying {count} earlier check{'' if count == 1 else 's'} on the project as it is, before the first turn",
                actor="chromium",
                proving=count,
            )
        passed: list[str] = []
        failing: list[str] = []
        warning = ""
        noted = {label for c in ctx.unbuilt for label in check_labels(c)}  # no earlier checks until they pass here
        causes = " ".join(cannot.values())
        why = ""  # why the replay did not run, in the words of what failed (#304)
        ran = not count  # every earlier check was seen to pass on these files: there is nothing to replay
        not_started = _start_app(ctx, []) if count else None
        if count and not_started is None and ctx.app is not None:
            path = ctx.run.path / BASELINE_DIR
            path.mkdir(parents=True, exist_ok=True)
            folder = RunDir(run_id=f"{ctx.run.run_id}/{BASELINE_DIR}", path=path)
            session = VerificationSession(ctx.project, folder, verifier=Verifier(llm_provider=None, runner=ctx.runner), config=ctx.config())
            if ctx.signed_in_before or state.get("signed_in_before"):
                # The same steps signed in a moment ago, before anything was spent: this sign-in is tried as
                # often as a replay's after a turn, and a dev server is given the time its checks get (#304).
                session.sign_in_tries = SIGN_IN_TRIES
                session.sign_in_scale = _sign_in_scale(ctx.app)
            result = await session.verify(ctx.app, to_replay, judged_policy=ctx.settings.judged_policy, on_check=_replay_watcher(ctx))
            write_whole(path / "run-result.json", result.model_dump_json())  # what the baseline is read from, kept
            if result.no_browser:  # nor could what a coding turn makes be checked (#429)
                return {"terminal": "needs_human", "reason": _nothing_spent(result.no_browser), "elapsed": ctx.elapsed()}
            ran = bool(result.contracts)  # none when the page did not load or the sign-in failed
            if result.sign_in_tries > 1 and not result.sign_in_failed:
                ctx.event(
                    "strategy",
                    f"Before the first turn: signed in on try {result.sign_in_tries} (at most {SIGN_IN_TRIES} are made). The "
                    "sign-in page was not ready at first; later tries wait for it to go quiet and give each step longer.",
                )
            if not ran:
                why = " ".join(result.decision.reasons[:2]) or "no check could be replayed"
            passed, failing = baseline_checks(result)
            warning = already_failing_line(result, noted)  # which checks, and why: the reason is not left in the file
            causes = " ".join(said for said in (baseline_causes(result, noted & set(failing)), causes) if said)
            failing = [label for label in failing if label not in noted]
        elif count:
            why = (not_started or "the app is not running").splitlines()[0]
        if not ran:
            ctx.event("strategy", no_baseline_line(why, [c for c in ctx.unbuilt if c.id not in cannot]))
        elif failing:
            ctx.event("strategy", warning, stale=len(failing))
        found: dict[str, Any] = {"ran": ran, "passed": passed, "failing": failing}
        if not ran:
            found["why"] = why
        if ran and earlier is not None and reused:
            # Passing then stands for passing now. Had the replay of the rest not run, nothing would be taken from memory.
            found.update(passed=sorted({*reused, *passed}), reused=len(reused), reused_from=earlier.run)
        if ran and key is not None:
            keep_for_reuse(ctx.run.path / BASELINE_DIR, key[0], key[1], found["passed"])
        return {"baseline": found, "elapsed": ctx.elapsed(), **_never_passed(ctx, state, found, set(cannot), causes)}

    # -- coder_turn: the coding agent edits files --------------------------------------------

    async def coder_turn(state: LoopState) -> dict[str, Any]:
        # The turn this run was stopped in, when the resume found one it can continue (graph/cut_off.py). It is
        # for this visit alone: a visit that ends before a turn runs (a correction, a budget) leaves it behind.
        cut, ctx.cut_off = ctx.cut_off, None
        updates = await _coder_turn(state, cut)
        if cut is not None:
            say_put_back(ctx, cut)
        return updates

    async def _coder_turn(state: LoopState, cut: CutOffTurn | None) -> dict[str, Any]:
        correction = ctx.take_correction()
        if correction:
            return {"correction": correction}
        if ctx.elapsed() > ctx.settings.wall_clock:
            return {"terminal": "timed_out", "reason": "Wall-clock budget used up."}
        if state.get("n", 0) == 0:  # before the first turn is paid for
            cannot_start = await _before_spending_problem(ctx)
            if cannot_start:
                return {"terminal": "needs_human", "reason": cannot_start}
        elif ctx.app is not None and port_held(ctx.app.problem):
            # The last restart (for a replay, or after files were put back) found a port taken. What the next turn
            # changes could not be checked, so the app is tried once more before that turn is paid for.
            error = _start_app(ctx, []) or ""
            if port_held(error):
                why = f"what it changes could not be checked, because the app does not start: {error.splitlines()[0]}"
                return {"terminal": "needs_human", "reason": f"Stopped after attempt {state.get('n', 0)}, with no further coding turn: {why}"}
        cost = state.get("cost_usd", 0.0)
        remaining = None
        if ctx.settings.budget_usd is not None:
            remaining = ctx.settings.budget_usd - cost
            if remaining <= 0:
                return {"terminal": "budget_exhausted", "reason": "Spending budget used up."}
        # The one budget for the whole run: what this agent and Contexer's own agents have spent together.
        used_up = ctx.spent(cost)
        if used_up:
            return {"terminal": "budget_exhausted", "reason": f"Stopped: {used_up}."}
        total_left = ctx.budget.total_left() if ctx.budget is not None else None
        if total_left is not None:
            remaining = total_left if remaining is None else min(remaining, total_left)

        n = state.get("n", 0) + 1
        fresh = state.get("fresh", True)
        hung = hung_turns(_attempts(state))  # turns that built nothing: they are no repair, and make room for one more (#434)
        doing = "implementing" if n - hung == 1 else "repairing"
        coder = ctx.coder(state, n)  # the second model's agent, from the attempt the run switched at
        _announce_checks(ctx)
        most = ctx.settings.max_repair_rounds + 1 + hung
        ctx.detail(
            "attempt-start", n=n, most=most, doing=doing, fresh=bool(fresh and n > 1), agent=coder.describe(), model=coder.model, actor="coder"
        )
        ctx.event("phase", f"Attempt {n}: {doing}{' (fresh session)' if fresh and n > 1 else ''} with {coder.describe()}")
        # Every prompt to the coding agent passes here: the first instruction, a repair, a restated job. What is
        # sent is masked, and the same text is kept as evidence in the run folder (never in a snapshot or a hand-off).
        stopped_in = state.get("stopped_commands") or []
        sent = ctx.for_the_coder("\n\n".join([state["prompt"], *([stopped_commands_note(stopped_in)] if stopped_in else [])]))
        prompt_file = ctx.attempt_dir(n).path / PROMPT_FILE
        begun = prompt_file.is_file()  # by an earlier process, which was stopped or killed in this turn
        keep_before_the_first_turn(ctx, begun=begun or n > 1)
        write_whole(prompt_file, sent)
        # What the agent does, says and uses while it works is passed on as events, and so is its silence. Its
        # session is written beside the checkpoint as soon as it says it: this node returns nothing until the
        # turn ends, and a turn that is cut off never returns (issue 238).
        session = TurnSession(ctx.run.path, n, coder)
        told = TurnEvents(ctx, coder, on_session=session)
        # A resumed run has a new adapter that knows nothing of the session it continues (issue 209).
        totals = coder.session_totals()
        if totals is not None:
            totals.carry(state.get("session_totals") or {})

        async def run(prompt: str, in_session: str | None) -> AgentTurn:
            return await coder.run_turn(
                ctx.project,
                prompt,
                session_id=in_session,
                timeout=ctx.settings.turn_timeout,
                budget_usd=remaining,
                on_progress=told.watcher,
                silence_timeout=ctx.settings.silence_timeout,
                call_timeout=ctx.settings.call_timeout,
            )

        turn: AgentTurn | None = None
        lost = 0.0  # what a try to continue a cut-off turn cost, when its session could not be continued
        # How long the session this turn continues had waited: what its first call reads from the cache depends on it.
        ended = state.get("turn_ended")
        idle = None if fresh or ended is None else round(max(0.0, time.time() - ended), 1)
        before_turn[n] = await asyncio.to_thread(fingerprint, ctx.project) | ctx.shadow.repositories()  # what no snapshot holds (#227, #466)
        if state.get("note_repair"):  # on a model's word alone: what git ignores is named as well, as an undo does not bring it back
            before_turn[n] |= await asyncio.to_thread(_ignored, ctx)
        for path in [*changed_since_the_start(ctx), *changed_inside(ctx)] if begun else ():
            before_turn[n].pop(path, None)  # changed before the stop: it counts as changed in this turn
        quiet = asyncio.create_task(told.say_when_quiet())
        try:
            if cut is not None and cut.n == n:
                turn, lost = await continue_turn(ctx, state["current"], cut, session, run)
                if turn is not None:
                    write_whole(prompt_file, continued_prompt(sent))
            if turn is None:
                turn = await run(sent, None if fresh else state.get("session_id"))
        finally:
            quiet.cancel()
        forget_turn(ctx.run.path)  # the turn ended: the record is of a turn under way (a stop never gets here)
        # The turn's first and last model call, as the adapter reported them on the way (issue 241, step 5).
        # And how many of its tool calls named a path under Contexer's own records (#301): counted from what the
        # adapter reported, so it is there for every agent and for a call that was refused.
        # What the agent said and why it stopped are masked here, once: they go on to run.json, the report, the
        # terminal and the pull request. The adapter cut them, and knows no secret.
        masker = Masker(ctx.secrets())
        mask = masker.cut_text
        # The command a turn was stopped in (#324) is a model's text: masked whole, then cut, and only then quoted.
        command = quoted_command(turn.stopped_command, masker.text)
        error, early = mask(turn.error or ""), mask(turn.stopped_early or "")
        if turn.status == "failed":
            error = then_say(error, coder.lacks(error))
        turn = turn.model_copy(
            update={
                "summary": mask(turn.summary),
                "error": (f'{error} The command: "{command}".' if command else error) or None,
                "stopped_early": f'{early} ("{command}")' if command else early,
                "stopped_command": command,
                "permission_denials": [mask(said) for said in turn.permission_denials],
                "first_call": turn.first_call or told.calls.first,
                "last_call": turn.last_call or told.calls.last,
                "records_read": max(turn.records_read, told.records_read),
                # What it said that doubts a check, while it worked and at the end (#250): shown, never a verdict.
                "doubts": turn_doubts(told.doubts, mask(turn.summary)),
            }
        )
        if turn.records_read:
            ctx.event("agent-notice", records_read_line(turn.records_read))
        cost += lost + (turn.cost_usd or 0.0)
        ctx.spent(cost)  # so the agents that run next see it
        kept: dict[str, Any] = {"session_totals": {**(state.get("session_totals") or {}), **totals.saved()}} if totals is not None else {}
        if command:
            kept["stopped_commands"] = [*(c for c in stopped_in if c != command), command][-MAX_STOPPED_COMMANDS:]
        if ctx.signed_in_before:
            kept["signed_in_before"] = True  # asked before the first turn, in this process (`_sign_in_problem`)
        return {
            "n": n,
            "turn": turn.model_dump(mode="json"),
            "session_id": turn.session_id or state.get("session_id"),
            "cost_usd": cost,
            "turn_ended": time.time(),
            "turn_idle": idle,
            **kept,
        }

    # -- guard_snapshot: keep what the agent did, and check it left "done" alone -----------

    async def guard_snapshot(state: LoopState) -> dict[str, Any]:
        assert ctx.guard is not None
        n = state["n"]
        turn = AgentTurn.model_validate(state.get("turn"))
        tampered = ctx.guard.restore_if_changed()
        snapshot = ctx.shadow.snapshot(f"{ctx.run.run_id}/{n}", f"attempt {n}")
        changed = ctx.shadow.changed_paths(state["current"], snapshot)
        if changed:
            _files_changed(ctx)
        # The pass a review set aside to ask for this turn, when the turn did not end as a turn should (#281).
        accepted = state.get("review_passed")
        unfinished_repair = accepted is not None and (not turn.ok or bool(turn.stopped_early))
        hung = hung_turns(_attempts(state))
        attempt = Attempt(
            n=n,
            kind="implement" if n - hung == 1 else "repair",
            fresh_session=state.get("fresh", True),
            model=ctx.coder(state, n).model,
            idle_seconds=state.get("turn_idle"),
            agent=turn,
            snapshot=snapshot,
            changed_files=changed,
            outcome="error",
            score=-(10**6),
        )
        ctx.event(
            "agent-done",
            turn_line(turn, changed),
            n=n,
            status=turn.status,
            error=turn.error if turn.error and not turn.ok else None,  # why it did not complete, for the screen
            seconds=round(turn.duration_seconds, 1),
            cost_usd=turn.cost_usd,
            files=len(changed),
            spent_usd=state.get("cost_usd", 0.0),
            tool_calls=turn.tool_calls,
            records_read=turn.records_read,
            tokens=turn.tokens,
            # The same tokens by what they are paid as, where the agent says the parts (issue 241).
            usage=turn.usage.model_dump() if turn.usage is not None else None,
            # The first model call on its own, and how long the session had waited for it: what a cache gave (step 5).
            first_call=turn.first_call.model_dump() if turn.first_call is not None else None,
            idle_seconds=attempt.idle_seconds,
        )
        if (turn.status == "timeout" or turn.stopped_early) and changed and not unfinished_repair:
            # The adapter says so (AgentTurn.status, or stopped_early for a turn ended for another reason). The
            # files are checked as they are; a pass on them is still a pass, and the end of the run says the
            # agent never said it was done (facts.py: _caveats).
            stopped = (
                f"because {turn.stopped_early}" if turn.stopped_early
                else f"at its time limit ({ctx.settings.turn_timeout:g} s)"
            )  # fmt: skip
            ctx.event(
                "strategy",
                f"The coding agent was stopped {stopped} before it said it was done. "
                "The checks are replayed on the files as it left them.",
            )
        # A secret file the turn deleted is put back before the checks, and is still named as changed (``_outside_changes``).
        back = put_back_missing(ctx)
        links = [link for link in ctx.shadow.made_links if link not in state.get("outside_changes", [])]
        logs = ctx.shadow.changed_logs(state["current"], snapshot)  # of a database in the diff, which has none of the rows in it (#390)
        attempt.outside_changes = await _outside_changes(ctx, before_turn.pop(n, None), changed, [*back, *links, *logs], snapshot, ignored=bool(state.get("note_repair")))
        updates: dict[str, Any] = {
            "snapshots": {**state.get("snapshots", {}), str(n): snapshot},
            "current": snapshot,
            "changed": changed,
            "reverted_from": None,
            "elapsed": ctx.elapsed(),
            "outside_changes": sorted({*state.get("outside_changes", []), *attempt.outside_changes}),
            "put_back": sorted({*state.get("put_back", []), *back}),
        }
        if tampered and spent_on_advice(state):  # nothing a program saw in the code asked for the turn (graph/look.py)
            why = f"it changed a protected file ({', '.join(tampered)}), which was put back"
            updates.update(undo_advised_repair(ctx, state, attempt, why, _go_back, _restart_if_dependencies_changed))
        elif tampered:
            attempt.note = f"Agent modified what defines done (contracts, intent or contexer.toml): {', '.join(tampered)} (restored)."
            updates.update(terminal="tampered", reason=attempt.note)
        elif unfinished_repair and changed:
            # The turn a review asked for was stopped at its time limit, or failed, with files half changed. The
            # work it was asked on had passed, and the turn was for notes, not for a check: whatever it left is
            # not handed over, even where the checks would pass on it (#281: a turn stopped after 16 minutes
            # had rewritten the lock file, and was the attempt kept). The files go back to the attempt that passed.
            assert accepted is not None
            passed = state["snapshots"][str(accepted)]
            _go_back(ctx, passed)
            attempt.reverted_to = accepted
            why = (
                f"it was stopped at its time limit ({ctx.settings.turn_timeout:g} s)" if turn.status == "timeout"
                else turn.stopped_early or turn.error or turn.status
            )  # fmt: skip
            attempt.note = (
                f"The repair the review asked for did not complete ({why}); went back to attempt {accepted}, which passed. "
                "Its review's notes stay open."
            )
            ctx.event("revert", attempt.note)
            _restart_if_dependencies_changed(ctx, snapshot, passed)
            updates.update(
                current=passed,
                reverted_from=accepted,
                best=accepted,
                accepted=accepted,
                reviewed=n,  # what the review found on that attempt still stands; it is not read again
                terminal="succeeded",
                reason=f"Every check proven in the browser (attempt {accepted}). A repair the review asked for was undone.",
            )
        elif changed and (why := _past_its_bounds(ctx, state, snapshot, changed)):
            # A model's note was in the turn, and it did what such a note may not ask for. Nothing of it is run.
            updates.update(undo_advised_repair(ctx, state, attempt, why, _go_back, _restart_if_dependencies_changed))
        elif not changed and accepted is not None and not (turn.ok and attempt.outside_changes):
            # The turn a review asked for did not happen, or changed nothing. The work it was asked on had passed and
            # still stands, proven as it was: the same files are not replayed and the commands are not run again
            # (REL-19: 412 s were spent on that once), and the first review's notes stay what the run reports.
            # A local database that changed is reason enough to replay, though the app may have written to it by itself:
            # a migration looks the same from here, and what was proven was proven on the database before it.
            attempt.note = (
                f"The repair the review asked for changed no file; attempt {accepted} stands as it was proven, and its "
                "review's notes stay open."
                if turn.ok
                else f"The repair the review asked for did not complete ({turn.error or turn.status}); attempt {accepted} stands."
            )
            ctx.event("strategy", attempt.note)
            updates.update(
                accepted=accepted,
                reviewed=n,
                terminal="succeeded",
                reason=f"Every check proven in the browser (attempt {accepted}).",
            )
        elif not turn.ok and not changed and turn.stopped_command and hung < MAX_HUNG_TURNS:
            # Stopped in a command that did not end, not for a model that is gone: the agent can do the work without
            # that command. No repair round is used, as nothing was built that one could repair (#434). The count of
            # its own ends a run whose agent always hangs; the run's time and budget are asked before every turn.
            attempt.hung = True
            attempt.note = turn.error or turn.status
            session = turn.session_id or state.get("session_id")
            ctx.event(
                "strategy",
                f"Attempt {n} was stopped in a command before it changed a file. The agent goes on"
                f"{' in the same session' if session else ''}, without that command. It uses no repair round, and a run "
                f"goes on like this at most {MAX_HUNG_TURNS} times ({hung + 1} so far).",
            )
            updates.update(go_on_after=n, fresh=not session, prompt=go_on_prompt(state["prompt"]))
        elif not turn.ok and not changed:
            attempt.note = turn.error or turn.status
            attempt.hung = bool(turn.stopped_command)
            again = f" The run had gone on {MAX_HUNG_TURNS} times after a turn like that." if attempt.hung else ""
            updates.update(
                terminal="budget_exhausted" if turn.status == "budget_exceeded" else "agent_error",
                reason=f"The coding agent did not complete: {attempt.note}{again}",
            )
        updates["attempts"] = [*state.get("attempts", []), attempt.model_dump(mode="json")]
        return updates

    # -- ensure_app: the app runs the files as they are now ---------------------------------

    async def ensure_app(state: LoopState) -> dict[str, Any]:
        return {"app_error": _start_app(ctx, state.get("changed", []))}

    # -- test: replay every approved check in a browser ---------------------------------------

    async def test(state: LoopState) -> dict[str, Any]:
        n = state["n"]
        contracts = _contracts(ctx)
        folder = ctx.attempt_dir(n)
        error = state.get("app_error")
        replayed = state.get("replayed")
        if error is None and ctx.app is None:
            # A run resumed at this step: the process that started the app is gone.
            error = _start_app(ctx, [])
        if error is None and ctx.app is not None:
            stale = _stale(ctx, state)
            # What already failed before the first turn cannot change the verdict, and is not replayed in an
            # attempt: its verdict from then stands in for it (COST-10). It is replayed once more at the end.
            carried = _carried_from_baseline(ctx, stale)
            proving = check_count(contracts) - len(carried)
            _announce_checks(ctx)  # a run resumed here had no coding turn that told which checks are its own
            ctx.event("phase", f"Attempt {n}: proving {proving} checks in Chromium", n=n, proving=proving, actor="chromium")
            log_from = _log_size(ctx.run.server_log)
            session = VerificationSession(ctx.project, folder, verifier=Verifier(llm_provider=None, runner=ctx.runner), config=ctx.config())
            # The same steps signed in before the first turn: a sign-in that fails now is tried again first (#286).
            signed_in_before = bool(state.get("signed_in_before"))
            session.sign_in_tries = SIGN_IN_TRIES if signed_in_before else 1
            session.sign_in_scale = _sign_in_scale(ctx.app)
            replay = session.verify(
                ctx.app, _without(contracts, set(carried)), judged_policy=ctx.settings.judged_policy, on_check=_replay_watcher(ctx)
            )
            result = await measured(ctx, n, replay, session)  # with how the pages look where each passing check left them
            if result.sign_in_tries > 1 and not result.sign_in_failed:
                ctx.event(
                    "strategy",
                    f"Attempt {n}: signed in on try {result.sign_in_tries} (at most {SIGN_IN_TRIES} are made). The sign-in page "
                    "was not ready at first; later tries wait for it to go quiet and give each step longer.",
                )
            if result.sign_in_failed and signed_in_before and session.auth is not None:
                _judge_sign_in(ctx, state, result, session.auth)
            if no_browser := no_browser_line(result, _contract(ctx).id):
                result.decision = result.told(GateDecision(outcome="needs_action", reasons=[no_browser]))  # `score` ends the run
            if result.contracts:
                _put_back(result, contracts, carried)
            if (stale or _unjudged(ctx, state) or state.get("asked_as_found")) and result.contracts:
                # The same verdicts, decided again with what the baseline showed: a check that already
                # failed before the first turn is listed, and does not count against this change. With no
                # baseline, an earlier check that fails is listed as not judged (#304), and so is one that an
                # attempt before this one showed to fail on the code as it was found too (#370).
                _decide_again(ctx, state, result)
            result.decision.regressions = _regressions(state, result)
            if result.contracts:
                replayed = await _replay_before_repair(ctx, state, result, log_from)
                _flaky_on_the_same_files(ctx, state, result)
                replayed = _with_what_was_left(ctx, result, replayed)
        else:
            session = VerificationSession(ctx.project, folder, config=ctx.config())
            taken = port_taken_line(error or "", _contract(ctx).id)
            decision = (
                GateDecision(outcome="needs_action", reasons=[taken])  # nothing is known of the change: `score` ends the run
                if taken
                # Its first line: the rest is the end of the log, for the repair and `result.json`, not for a comment on an issue.
                else GateDecision(outcome="error", reasons=[f"App did not start: {(error or 'it did not say why').splitlines()[0]}"])
            )
            result = session.result(ctx.app, [], decision, error=error)
            if not result.server_log_tail and error:
                result.server_log_tail = error
        ctx.save_result(n, result)
        attempts = _attempts(state)
        attempts[-1].result_dir = str(folder.path)
        attempts[-1].kept_services = ctx.app.kept_services if ctx.app is not None else []
        return {"attempts": _dump(attempts), "replayed": replayed}

    # -- score: is it done, is it the best so far, is it worse ---------------------------------

    async def score_attempt(state: LoopState) -> dict[str, Any]:
        n = state["n"]
        contract = _contract(ctx)
        result = ctx.result(n)
        assert result is not None
        # All that keeps this attempt from a pass is what the app stopped: before the run ends on that, those
        # checks are replayed once more. What that replay shows is what is scored below (#292).
        replayed, replays, held = "", state.get("not_checked_replays", 0), {}
        replay_began = time.monotonic()
        if replays < NOT_CHECKED_REPLAYS and only_not_checked(result):
            replayed = await _replay_not_checked(ctx, state, result)
            if so_far := state.get("replayed"):
                held = {"replayed": _with_what_was_left(ctx, result, so_far)}
        attempts = _attempts(state)
        attempt = attempts[-1]
        if ctx.app is not None:
            # Again: a replay the Diagnoser asked for restarted them. Before the next start, which is about other files.
            attempt.kept_services = ctx.app.kept_services
        # Whether an earlier check that failed does so on the code as it was found too, with the same data: asked before
        # anything is held against the attempt, once for a check in a run (#370).
        asked = await ask_the_found_code(ctx, state, result, lambda: _start_app(ctx, [])) if result.contracts else {}
        # And whether a value the goal's own checks expect in a row they do not touch was ever on the page (#404).
        doubt_what_it_always_said(ctx, state, result)
        doubt_what_was_there_several_times(ctx, state, result)
        attempt.outcome = result.decision.outcome
        attempt.verified, attempt.refuted, attempt.unverified = (
            result.decision.verified,
            result.decision.refuted,
            result.decision.unverified,
        )
        attempt.score = score(result, contract.id)
        attempt.could_not_sign_in = bool(result.sign_in_failed)
        sigs = signatures(result)
        attempt.signatures = sorted(sigs)
        ctx.event(
            "verdict",
            f"Attempt {n}: {result.decision.headline()}",
            n=n,
            outcome=result.decision.outcome,
            verified=result.decision.verified,
            refuted=result.decision.refuted,
            unverified=result.decision.unverified,
            checks=_check_rows(result, contract.id),
            others_failing=_others_failing(result, contract.id),
            stale=len(result.decision.stale),
            not_judged=len(result.decision.not_judged),
            fails_as_found=len(result.decision.fails_as_found),  # those of them that fail on the code as it was found too
            regressions=[{"check": label, "attempt": broke} for label, broke in result.decision.regressions.items()],
            # Where the replay's time went besides the checks: putting the data back, and signing in.
            reset_seconds=result.reset_seconds,
            sign_in_seconds=result.sign_in_seconds,
            total=result.decision.total,  # what `verified` is out of, as the report and `runs show` count it
            no_check_ran=no_check_ran(result),  # why, beside "0 of 0 checks proven" (#286)
        )
        updates: dict[str, Any] = {"elapsed": ctx.elapsed(), **asked, **held}
        if replayed:
            updates["not_checked_replays"] = replays + 1
        if replayed or asked:
            updates["phases"] = with_phase(state.get("phases") or {}, "test", time.monotonic() - replay_began)

        snapshots = state.get("snapshots", {})
        accepted = state.get("review_passed")
        asked_on = ctx.result(accepted) if accepted is not None and str(accepted) in snapshots else None
        # What the repair of a review leaves to a person, and the attempt it was asked on did not (#370).
        to_judge = sorted(set(result.decision.fails_as_found) - set(asked_on.decision.fails_as_found)) if asked_on is not None else []
        if result.decision.outcome == "pass" and not to_judge:
            updates.update(best=n, terminal="succeeded", reason="Every check proven in the browser.")
            if worse := await worse_after_repair(ctx, state):
                updates.update(undo_advised_repair(ctx, state, attempt, worse, _go_back, _restart_if_dependencies_changed))
            updates["attempts"] = _dump(attempts)
            return updates

        if accepted is not None and str(accepted) in snapshots:
            # This attempt was the repair a review asked for, on work that had already passed. It broke a check, or one
            # fails since that nobody can judge, or nothing was seen of it, so it is undone: a review can ask for more, it
            # cannot take a pass away.
            _go_back(ctx, snapshots[str(accepted)])
            attempt.reverted_to = accepted
            unseen = repair_not_checked(result, asked_on, accepted, _sign_in_changed(ctx, snapshots[str(accepted)], snapshots[str(n)]))
            broke = "could not be checked" if result.no_browser else unseen if unseen else f"left {', '.join(to_judge)} failing, on the code as it was found too" if to_judge and result.decision.outcome == "pass" else "broke a check"
            attempt.note = f"The repair the review asked for {broke}; went back to attempt {accepted}, which passed."
            ctx.event("revert", attempt.note)
            _restart_if_dependencies_changed(ctx, snapshots[str(n)], snapshots[str(accepted)])
            updates.update(
                attempts=_dump(attempts),
                best=accepted,
                accepted=accepted,
                reviewed=n,  # what the review found on that attempt still stands; it is not read again
                current=snapshots[str(accepted)],
                reverted_from=accepted,
                terminal="succeeded",
                reason=f"Every check proven in the browser (attempt {accepted}). A repair the review asked for {f'{unseen}, so it ' if unseen else ''}was undone.",
            )
            return updates
        if no_browser := no_browser_line(result, contract.id):
            # Nothing was seen of this attempt, so it is compared with none before it, and its files stay (#429).
            ctx.event("strategy", no_browser)
            updates.update(attempts=_dump(attempts), best=n, terminal="needs_human", reason=no_browser)
            return updates
        # An attempt the Diagnoser had replayed is scored a second time: again from what stood before it was scored
        # first, so nothing is counted twice and it is not compared with itself (#353).
        before = state.get("before_score") or {}
        if before.get("n") != n:
            kept_then = {"best": state.get("best"), "best_score": state.get("best_score", UNSCORED), "stalled": state.get("stalled", 0)}
            before = {"n": n, **kept_then, "last_signatures": state.get("last_signatures", [])}
        best, best_score = before["best"], before["best_score"]
        current = state["current"]
        reverted_from: int | None = None
        usable = result.decision.outcome != "error"  # an app that does not start is never kept
        # Repairs in a row that did not raise the best score: what the switch to a second model is decided on.
        earlier = checked_before(attempts)
        stalled = before["stalled"] + 1 if earlier else 0
        # Which attempt is kept is decided in one place (`controller/shared.py: kept_over`): less held against
        # it, then the higher score, then more expectations met; on a tie the later one is kept unless a pass
        # would be lost or it failed in exactly the same way (#309). An attempt carried over a change of the
        # checks has no result under these checks: any usable attempt beats it, as before.
        kept = ctx.result(best) if best is not None and best != n and best_score > CARRIED_SCORE else None
        if kept is not None:
            order = kept_over(result, kept, contract.id, {f"{c.id}/{k.id}" for c in _contracts(ctx) for k in c.criteria if k.check})
        else:
            order = "better" if attempt.score > best_score else "worse" if attempt.score < best_score else "neither"
        if usable and order in ("better", "later"):
            best, best_score = n, attempt.score
            stalled = 0 if order == "better" else stalled  # kept for being later is not progress
        elif best is not None and best != n and order == "worse":
            _go_back(ctx, snapshots[str(best)])
            attempt.reverted_to = best
            reverted_from = best
            attempt.note = f"Worse than attempt {best}; reverted to it. {proved_more_line(ctx, [n], best)}".strip()
            ctx.event("revert", attempt.note)
            _restart_if_dependencies_changed(ctx, snapshots[str(n)], snapshots[str(best)])
            current = snapshots[str(best)]

        repeated = sorted({sig_label(s) for s in sigs & set(before["last_signatures"])})
        updates.update(
            attempts=_dump(attempts),
            best=best,
            best_score=best_score,
            current=current,
            reverted_from=reverted_from,
            repeats={**state.get("repeats", {}), str(n): repeated},
            last_signatures=sorted(sigs),
            stalled=stalled,
            before_score=before,
        )
        limited = only_not_checked(result, {a.n: r for a in attempts[:-1] if (r := ctx.result(a.n)) is not None}, replayed=replayed)
        no_sign_in = could_not_sign_in(result, signed_in_before=bool(state.get("signed_in_before")))
        # A second coding model that was set, that has not had a turn, and for which there is a round left.
        second_waits = ctx.escalation is not None and state.get("escalated_at") is None and n - hung_turns(attempts) <= ctx.settings.max_repair_rounds
        if limited:
            # All that is left is what the app's rate limit, or a lost session, stopped: nothing to repair (#283, #290).
            ctx.event("strategy", limited)
            updates.update(terminal="needs_human", reason=limited)
        elif no_sign_in:
            # Contexer's own sign-in failed on a change that did not touch it: nothing for a coding agent to fix (#286).
            ctx.event("strategy", no_sign_in)
            updates.update(terminal="needs_human", reason=no_sign_in)
        elif taken := port_taken(result):
            # A port the app or a service needs is taken, by a program no coding turn may stop.
            ctx.event("strategy", taken)
            updates.update(terminal="needs_human", reason=taken)
        elif usable and (doubt := only_doubted((ctx.result(best) if reverted_from is not None else None) or result)):
            # Every failure left is one a comparison of the checks' steps doubts: no coding turn is spent on a
            # check no correct page can pass, and no lead about it is asked for (#250, #312). Code, not a model.
            ctx.event("strategy", f"No further coding turn: {doubt}")
            updates.update(terminal="needs_human", reason=f"Stopped after attempt {n}, with no further coding turn: {doubt}")
        elif usable and not second_waits and (such := only_such_passes(state, result)):
            # The turn found nothing to change in the code, and what is left is for a person to set (#366). Said of this
            # attempt, also when the one before it is kept: they have the same files. The crash is real, so a second coding
            # model that was set has its turn first, as below.
            ctx.event("strategy", f"No further coding turn: {such}")
            updates.update(terminal="needs_human", reason=f"Stopped after attempt {n}, with no further coding turn: {such}")
        elif n - hung_turns(attempts) > ctx.settings.max_repair_rounds:
            # The files that are left are the kept attempt's, so what is said of the failure is what its replay
            # saw, and which attempt that is (#309: attempt 3's evidence was quoted for attempt 1's code).
            left = (ctx.result(best) if best is not None and best != n else None) or result
            only_unverified = left.decision.refuted == 0 and left.decision.outcome == "needs_action"
            which = f" ({kept_words(best, n)})" if best is not None and n > 1 else ""
            # A check that failed in exactly the same way twice or more is said to be in doubt here too (#250).
            again = repeated_line([a for a in attempts if a.n >= (state.get("escalated_at") or 0)])
            updates.update(
                terminal="needs_human" if only_unverified or state.get("app_error") else "failed_checks",
                reason=f"Not all checks passed after {ctx.settings.max_repair_rounds} repair round(s){which}. "
                + "; ".join(left.decision.reasons[:3])
                + (f" {again}" if again else ""),
            )
        elif earlier and attempt.changed_files and reverted_from is None and (unseen := never_seen(result, repeated)):
            # The element is on the page and the turn changed files: no third turn is spent on it (#284).
            updates.update(
                terminal="needs_human",
                reason=f"Stopped after attempt {n}, with no further coding turn: {unseen}. That is the same as in attempt {earlier}, though "
                "the code changed in between and the element is on the page, so the check may be what is wrong, not the code. "
                "Correct the check and approve it again.",
            )
        elif (ctx.escalation is None or state.get("escalated_at") is not None) and (
            repeating := same_failure_line(
                [a for a in attempts if a.n >= (state.get("escalated_at") or 0)], result, doubted=bool(doubted_check(state, earlier))
            )
        ):
            # The same checks, expectations and values again: no further turn is spent on it (#309, #250). A second
            # coding model that was set still gets its turns: the count is of one model's attempts, and it is not
            # made while that model waits.
            updates.update(terminal="needs_human", reason=f"Stopped after attempt {n}, with no further coding turn: {repeating}")
        if usable:
            # Kept for the end of the run, whatever it ends as: a doubted check that passes later is said too.
            doubted = with_doubts(state.get("doubted") or {}, result, n)
            if doubted:
                updates["doubted"] = doubted
        return updates

    # -- review: the diff of a passing attempt is read before the run ends --------------------------

    async def review_node(state: LoopState) -> dict[str, Any]:
        n = state["n"]
        updates: dict[str, Any] = {"reviewed": n}
        await look_at_the_rest(ctx, state)  # the pages no check ended on, once the checks are done with the app
        if state.get("note_repair") and spent_on_advice(state) and not ctx.shadow.changed_paths(state["snapshots"][str(state.get("review_passed"))], state["snapshots"][str(n)]):
            # The turn moved only what no snapshot holds, and the checks passed on it. The code is what the first review read.
            ctx.event("strategy", "The repair the review asked for changed no file, so the review's notes stand as they were. The change is not read again.")
            return updates
        left = await still_open(ctx, state, _run_as_for_a_replay)  # of what a person approved to go from the pages, when the run is for that
        looks = [*left, *without_what_is_open(look_notes(ctx, state), left)]  # said here, with the review off too
        if not ctx.settings.review:
            if left:
                updates["review"] = [note.model_dump(mode="json") for note in left]
            if blocking_notes(left):
                updates.update(_one_more_turn(ctx, state, restyle_repair_prompt(left, [], **for_the_repair(ctx, n))))
            return updates
        snapshots = state["snapshots"]
        passed = snapshots[str(n)]
        contract = _contract(ctx)
        # The form is compared with the page's own before the Reviewer reads: it is asked whether the goal means what is missing (#509).
        updates.update(await _what_the_form_lacks(ctx, state, contract))
        ctx.event("phase-quiet", "Reading the change before it is handed over", **_crew(ctx, "reviewer"))
        # All of it: the scans look for a secret in it. ``review`` masks and cuts what a model reads.
        change = ctx.shadow.diff(snapshots["0"], passed, max_chars=None)
        found = await review(
            change,
            ctx.project,
            ctx.model_for("reviewer"),
            intent=quoted_goal(contract.goal, contract.origin),
            checks=[c.description for c in contract.criteria],
            uncovered=[*contract.unchecked_lines(), *contract.unobservable_lines()],
            behaviours=ctx.behaviours(state),  # what a note may quote as the goal's, beside the goal and the checks (#314)
            assumed=[*(reading.line() for reading in contract.narrowed), *updates.get("unused_now", contract.unused_lines()), *ctx.assumed(state)],
            no_field=updates.get("no_field", ""),
            # A text of the app that a repair took out after a failure that named it: by code, for a person (#355).
            known=taken_out(
                _repair_turns(ctx, state),
                change,
                ctx.asked_for(state),
                wanted_gone=ctx.wanted_gone(),
                final=lambda: _source(ctx, passed),
                secrets=ctx.secrets(),
            ),
            sources=ctx.sources(state) if ctx.model_for("reviewer") is not None else (),
            # Where the work was said to be: the files named here are the ones the change was expected to touch.
            plan="\n".join([state.get("brief", ""), *(" ".join(lead.values()) for lead in state.get("leads", {}).values())]),
            dependency_lookup=dependency_lookup(ctx.project),
            # The run's settings say it for the estimate; the file is read again here, as it was before.
            prove=ctx.settings.prove_notes and prove_notes(ctx.project),
            command_timeout=ctx.settings.command_timeout,
            run_dir=ctx.run.path,
            budget=ctx.budget,
            max_steps=_steps(ctx, "reviewer", DEFAULT_REVIEW_STEPS),
            secrets=ctx.secrets(),
            on_command=ctx.command_event,
            commands_before=[CommandRun.model_validate(ran) for ran in state.get("baseline_commands") or []],
        )
        if found.prover is not None and (spent := found.prover.describe()):
            ctx.event("strategy", spent)  # what was spent on proving the notes, and whether anything was handed in
        # A project command may write files (a formatter, a snapshot test). What passed is the snapshot.
        _back_to(ctx, passed)
        # The repair this review follows was asked for on a test a model wrote. The same test is run again:
        # kept in the project when it passes now, dropped when it does not (crew/reviewer.py: settle_proofs).
        earlier = [ReviewNote.model_validate(note) for note in state.get("review_proofs", [])]
        if earlier:
            updates["review_proofs"] = []
            settled, kept = settle_proofs(earlier, ctx.project, min(ctx.settings.command_timeout, PROOF_TIMEOUT))
            _back_to(ctx, passed)  # what a test run wrote, and every test that is not kept
            for note in settled:
                if note.proof is not None and note.proof.status == "kept":
                    write_proof(ctx.project, note.proof)
            if kept:
                # The review's lint and typecheck ran before the kept tests were there: they read them now,
                # and a test they fail on is not handed over (crew/reviewer.py: check_kept_tests).
                settled, _checked = check_kept_tests(settled, ctx.project, found.commands, ctx.settings.command_timeout, ctx.command_event)
                _back_to(ctx, passed)  # what a command wrote (a formatter), and every test that is not kept
                kept = [note.proof.file for note in settled if note.proof is not None and note.proof.status == "kept"]
                for note in settled:
                    if note.proof is not None and note.proof.status == "kept":
                        write_proof(ctx.project, note.proof)
                settled = name_agents_files(settled, ctx.project)  # a file the repair wrote where a test was dropped
                dropped = [note.proof.file for note in settled if note.proof is not None and note.proof.status == "dropped"]
                if dropped:
                    ctx.event("strategy", f"Dropped {len(dropped)} test(s) a model wrote for the review's notes: they pass after the repair, and the project's lint or typecheck failed with them in place ({', '.join(dropped)}).")
            if kept:
                # A test file is added to what passed. The checks were proven without it, and it is no part
                # of the app; it is in the hand-over, named as a model's.
                passed = ctx.shadow.snapshot(f"{ctx.run.run_id}/{n}", f"attempt {n}")
                attempts = _attempts(state)
                attempts[-1].snapshot = passed
                attempts[-1].changed_files = sorted({*attempts[-1].changed_files, *kept})
                updates.update(snapshots={**snapshots, str(n): passed}, current=passed, attempts=_dump(attempts))
                ctx.event("strategy", f"Kept {len(kept)} test(s) a model wrote for the review's notes: failing before the repair, passing after it ({', '.join(kept)}).")
            open_still = [note for note in settled if note.proof is not None and note.proof.status == "still_fails"]
            if open_still:
                ctx.event("strategy", f"{len(open_still)} test(s) a model wrote for the review's notes still fail after the repair; the note(s) stay open and the test(s) are dropped.")
            found.notes = [*found.notes, *settled]
        # A message that came outside the window when a check pressed, as the replay of this attempt measured it (#508).
        found.notes = [*_sight_notes(ctx, state["n"], contract), *found.notes]
        # What the checks leave unchanged in the form they save is changed once, by code (#446).
        updates.update(await _other_fields(ctx, state, contract, found))
        # The button that saves a form is pressed twice in a row, once, by code (#630).
        updates.update(await _double_press(ctx, state, contract, found))
        # One note that quotes the goal and has no test is put to the browser, once in a run (#314).
        updates.update(await _review_check(ctx, state, contract, found))
        if found.status != "scan_only":
            updates["agents"] = _used(state, "reviewer", found, _cost(ctx, found))
            if found.status != "ok":
                ctx.event("strategy", f"The Reviewer did not finish ({found.error or found.status}); the notes are what a program found.")
        # What a repair turn changed that was sent because Contexer could not sign in: for a person to read (#286).
        if repairs := sign_in_repairs(_attempts(state)):
            found.notes = [*found.notes, *sign_in_repair_notes(repairs, ctx.shadow.changed_paths(snapshots["0"], passed))]
        found.notes = [*found.notes, *looks]
        before = [ReviewNote.model_validate(note) for note in state.get("review", [])] if state.get("review_passed") is not None else []
        asked_about = state.get("note_repair")
        # A double click that sends twice is no verdict either: what a turn for it alone makes worse is undone as well (#630).
        if asked_about or (spent_on_advice(state) and any(note.source == "press" for note in blocking_notes(before))):
            if asked_about:
                updates["note_repair"] = {**asked_about, "read_again": found.status == "ok"}
            ran_before = [CommandRun.model_validate(ran) for ran in state.get("review_commands", [])]
            attempts = _attempts(state)
            why, was_there = "", None
            if spent_on_advice(state):
                why = broke_a_command(ran_before, found.commands) or new_facts(before, found.notes)
                drafted = updates.get("review_check")
                earlier = await _before_the_turn(ctx, state, contract, drafted)
                if earlier == "passed":
                    why = why or "a check drafted from the review after it fails on its code and passes on the code before it"
                elif earlier == "refuted":
                    was_there = drafted  # a browser saw it on the code the turn is undone to as well: a person is told, as without the undo
                elif earlier == "not_run":
                    why = ""  # nobody knows whether the code before has the fault: what is handed over is what the browser saw
            if why:
                # Worse than before the turn, by what a program saw: the turn goes, and the first review's record stands.
                undone = undo_advised_repair(ctx, state, attempts[-1], why, _go_back, _restart_if_dependencies_changed)
                return {**undone, "attempts": _dump(attempts), **({"agents": updates["agents"]} if "agents" in updates else {}), **({"review": [*state.get("review", []), was_there]} if was_there else {})}
            if asked_about:
                found.notes = left_standing(before, attempts[-1].changed_files, found.notes)
        updates["review"] = [note.model_dump(mode="json") for note in found.notes]
        # Kept, not only shown to the Reviewer: how each of the project's commands ended. What it printed stays
        # out (a failing or unfinished command's last lines are in its note); for one that was not run it is why.
        updates["review_commands"] = [
            ran.model_dump(mode="json", exclude=set() if ran.status == "not_run" else {"output_tail"}) for ran in found.commands
        ]
        for unknown in command_caveats(found.commands):
            ctx.event("strategy", unknown)  # said when it happens; the last line of the run says it again
        to_fix = found.blocking
        # What only a model stands behind may be in that turn too, as its reading (#262). Not in one for the looks a person
        # approved to go: that turn is for the person's list.
        ask = may_ask(found.notes) if ctx.settings.repair_notes and repair_notes(ctx.project) and not blocking_notes(left) else []
        turn: dict[str, Any] = {}
        if to_fix or ask:
            others = [note for note in found.notes if note not in left]
            asked_for = blocking_notes(left)
            if asked_for:
                prompt = restyle_repair_prompt(asked_for, others, **for_the_repair(ctx, n))
            elif ask:
                prompt = notes_repair_prompt(found.notes, ask, ctx.shadow.changed_paths(snapshots["0"], snapshots[str(n)]), bool(to_fix))
            else:
                prompt = review_repair_prompt(found.notes)
            turn = _one_more_turn(ctx, state, prompt)
        if turn:
            proven = [note.model_dump(mode="json") for note in proven_notes(found.notes)]
            updates.update(turn, review_proofs=proven, note_repair={"n": n + 1, "asked": [as_asked(note).model_dump() for note in ask]} if ask else {})
        if found.notes:
            # What a repair would be asked to fix is named, not only counted: a person reads why a turn is spent.
            named = f": {_first_sentence(to_fix[0].explanation)}" if to_fix else ""
            # A model's high note that its own test did not support holds no pull request (#248): said here,
            # and `high` counts the ones a person has to read before merging.
            released = sum(1 for note in found.notes if note.severity == "high" and contradicted(note))
            not_held = (
                f"; {released} high note(s) do not hold the pull request: the test written for each did not support it"
                if released
                else ""
            )
            put_to_it = f"; {len(ask)} a model's reading, put to the coding agent once: {_first_sentence(ask[0].explanation)}" if turn and ask else ""
            ctx.event(
                "review",
                f"Review: {len(found.notes)} note(s), {len(to_fix)} to fix{named}{put_to_it}{not_held}",
                notes=len(found.notes),
                to_fix=len(to_fix),
                high=len(holding_notes(found.notes)),
            )
        return updates

    # -- triage: what next ------------------------------------------------------------------------

    async def triage_node(state: LoopState) -> dict[str, Any]:
        correction = ctx.take_correction()
        if correction:
            return {"correction": correction, "move": ""}
        n = state["n"]
        situation = _situation(ctx, state)
        switch = _switch_models(ctx, state, situation)
        decision = switch or await triage(
            situation,
            ctx.model_for("triage"),
            run_dir=ctx.run.path,
            budget=ctx.budget,
            secrets=ctx.secrets(),
            max_steps=_steps(ctx, "triage", DEFAULT_TRIAGE_STEPS),
        )
        updates: dict[str, Any] = {
            "move": decision.move,
            "decisions": [*state.get("decisions", []), decision.model_dump(mode="json")],
        }
        if switch is not None:
            updates["escalated_at"] = n + 1
        if decision.source == "model" or decision.rejected:
            updates["agents"] = _used(state, "triage", decision, _cost(ctx, decision))
        if decision.rejected:
            ctx.event("strategy", decision.rejected)
        # Whether the session is worth continuing is code's choice, from what the turns measured, and it is
        # said with its numbers: when it took the session away from what Triage could choose, and when the
        # session is continued. Where the rules took its reason as their own, the line below says it.
        choice = session_choice(situation.session)
        # Only where the session could have been continued at all: not after a revert, or with no round left.
        otherwise_legal = "repair_same_session" in legal_moves(situation.model_copy(update={"session": None}))
        told_already = choice is None or choice.reason == decision.reason
        if choice is not None and otherwise_legal and not told_already and (choice.fresh or decision.move == "repair_same_session"):
            kept = situation.session.model_dump() if situation.session is not None else {}
            ctx.event("strategy", choice.reason, session="fresh" if choice.fresh else "continue", n=n, **kept)
        if decision.source == "model":
            ctx.event("strategy", f"Triage: {MOVE_LABELS[decision.move]}. {decision.reason}", move=decision.move, source="model", n=n)
        elif decision.move != "repair_same_session":
            ctx.event("strategy", decision.reason, move=decision.move, source="rules", n=n)
        else:
            ctx.detail("strategy", move=decision.move, source="rules", n=n)

        if decision.move == "stop":
            result = ctx.result(n)
            only_unverified = result is not None and result.decision.refuted == 0 and result.decision.outcome == "needs_action"
            updates.update(
                terminal="needs_human" if only_unverified or state.get("app_error") else "failed_checks",
                reason=f"Stopped after attempt {n}: {decision.reason}",
            )
            # Out of money is its own ending: the work may be fine, there is nothing left to pay for the next turn.
            used_up = ctx.spent(state.get("cost_usd", 0.0))
            if used_up:
                updates.update(terminal="budget_exhausted", reason=f"Stopped after attempt {n}: {used_up}.")
        elif decision.move == "rollback_and_retry":
            best = state.get("best")
            snapshots = state.get("snapshots", {})
            if best is not None and str(best) in snapshots:  # legal_moves guarantees it; a missing snapshot must not crash a run
                _go_back(ctx, snapshots[str(best)])
                attempts = _attempts(state)
                attempts[-1].reverted_to = best
                attempts[-1].note = f"No better than attempt {best}; Triage went back to it."
                ctx.event("revert", attempts[-1].note)
                _restart_if_dependencies_changed(ctx, snapshots[str(n)], snapshots[str(best)])
                updates.update(attempts=_dump(attempts), current=snapshots[str(best)], reverted_from=best)
        if decision.move in ("fresh_approach", "rollback_and_retry"):
            updates["fresh"] = True
        elif decision.move == "repair_same_session":
            updates["fresh"] = False
        return updates

    # -- ask_user: the run waits for a person ---------------------------------------------------

    async def ask_user(state: LoopState) -> dict[str, Any]:
        n = state["n"]
        decisions = state.get("decisions", [])
        result = ctx.result(n)
        answer = interrupt(
            {
                "kind": "ask",
                "attempt": n,
                "question": decisions[-1]["reason"] if decisions else "",
                "failing": sorted({sig_label(s) for s in signatures(result)}) if result is not None else [],
            }
        )
        _files_changed(ctx)  # the run waited for a person, who may have set a key in .env, or changed any file
        answer = answer if isinstance(answer, dict) else {}
        asked = state.get("asked", 0) + 1
        typed = str(answer.get("correction") or "").strip()
        if typed and ctx.model_for("intent") is not None:
            return {"correction": typed, "asked": asked}
        if answer.get("stop"):
            return {"asked": asked, "terminal": "needs_human", "reason": f"Stopped at your request after attempt {n}."}
        # The person answered; how the repair continues is the rules' call (they were just asked once).
        repeated = state.get("repeats", {}).get(str(n), [])
        fresh = bool(repeated) or state.get("reverted_from") is not None or not state.get("session_id")
        costly = session_choice(session_cost(state, time.time()))
        fresh = fresh or (costly is not None and costly.fresh)
        return {"asked": asked, "answer": str(answer.get("answer") or typed).strip(), "fresh": fresh}

    # -- diagnose: write the repair prompt ---------------------------------------------------------

    async def diagnose_node(state: LoopState) -> dict[str, Any]:
        n = state["n"]
        contract = _contract(ctx)
        result = ctx.result(n)
        assert result is not None
        best, reverted_from = state.get("best"), state.get("reverted_from")
        scored = set(_attempts(state)[-1].signatures)
        if reverted_from is None and signatures(result) != scored:
            # Only the replay below leaves this here, and it was kept before this node returned: the run was
            # stopped in between and resumed. `score` reads the same result and says what it is worth.
            return {"score_again": n}
        # After a revert the files are the best attempt's, so its failures are the ones to fix.
        shown = (ctx.result(best) if reverted_from is not None else None) or result
        app_error = state.get("app_error")
        tried = _tried(state)
        # A failure that is a fact about the check itself is set aside (doubt.py): the coding agent is not shown
        # it, the Diagnoser is not asked to explain it, and a lead about it is not passed on (#250, #312).
        failures = _failures(shown, contract.id)
        aside = set_aside(failures)
        failures = [failure for failure in failures if not failure.suspect]
        updates: dict[str, Any] = {"score_again": None}
        replayed, section = state.get("replayed") or {}, ""
        diagnoser_model = ctx.model_for("diagnoser")
        if diagnoser_model is not None and failures and not app_error and not (ctx.budget is not None and ctx.budget.exhausted()):
            ctx.event("phase-quiet", "Reading the code for the cause", **_crew(ctx, "diagnoser"))
            found = await diagnose(
                failures,
                diagnoser_model,
                ctx.project,
                intent=quoted_goal(contract.goal, contract.origin),
                diff=ctx.shadow.diff(state["snapshots"]["0"], state["current"]),  # the Diagnoser cuts it, by what failed
                server_log=shown.server_log_tail,
                tried=tried,
                passing=_passing(shown),
                run_dir=ctx.run.path,
                budget=ctx.budget,
                max_steps=_steps(ctx, "diagnoser", DEFAULT_DIAGNOSER_STEPS),
                secrets=ctx.secrets(),
                baseline_ran=(state.get("baseline") or {}).get("ran"),
                not_judged=shown.decision.not_judged,
                changed_files=ctx.shadow.changed_paths(state["snapshots"]["0"], state["current"]),
                outside_changes=state.get("outside_changes", []),
                set_aside=aside,
            )
            updates["agents"] = _used(state, "diagnoser", found, _cost(ctx, found))
            about = lead_names(found.brief, aside)
            if about:
                # Refused in code, whatever the lead says: it is about a check no coding turn is spent on.
                ctx.event("strategy", f"The Diagnoser's lead was about {about}, a check a rule set aside for a person; it was not passed to the coding agent.")
                found.brief = None
            if found.status != "ok":
                ctx.event("strategy", f"The Diagnoser did not finish ({found.error or found.status}); the repair prompt holds what the browser saw, without a cause.")
            # A cause that is not in the code is not a coding agent's to fix: the failing checks are replayed first
            # (#250). Not after a revert: the files and the failures shown are then an earlier attempt's, and this
            # attempt's result is not theirs.
            if found.brief is not None and found.brief.found == "not_in_code" and reverted_from is None:
                updates["replayed"] = replayed = await _replay_without_a_cause(ctx, state, result)
                if signatures(result) != scored:
                    # A check passed, or fails for another reason than the one that was read about: the attempt is
                    # scored again on that, and what comes next is decided from there. The switch to a second model too.
                    switching = {"escalated_at": None} if state.get("escalated_at") == n + 1 else {}
                    return {**updates, **switching, "score_again": n}
            section = brief_section(found.brief, read=found.read, replayed=_said_of_replays(replayed, state))
            if section and found.brief is not None:
                # Kept for the next diagnosis: what the coding agent was told after this attempt.
                lead = {"cause": found.brief.cause, "instruction": found.brief.instruction, "found": found.brief.found}
                updates["leads"] = {**state.get("leads", {}), str(n): lead}
                if found.brief.found == "check":
                    # Said to the person when it is said; the run's reason says it again if the run does not pass.
                    ctx.event("strategy", doubt_line(masked_for_agent(found.brief.cause, ctx.secrets())))
        # Written after the replays above: it holds what the browser saw last, and nothing of what that replaced.
        prompt = repair_prompt(
            contract,
            shown,
            doubted={failure.label: failure.suspect for failure in aside},
            repeated=state.get("repeats", {}).get(str(n), []),
            reverted_from=reverted_from,
            app_error=app_error,
            fresh_session=state.get("fresh", False),
            others=ctx.others,
            # The second model starts where the first did: with the Planner's brief after the instruction.
            brief=with_style(ctx, state, state.get("brief", "") if state.get("escalated_at") == n + 1 else ""),
            tried=tried_for_fresh_session(tried),  # a fresh session has no memory of the leads; a continued one is not told
            start=ctx.app_start(),
        )
        said = _said_of_replays(replayed, state)
        if said and said not in section:  # a reading that found no cause says it itself
            prompt += "\n\n" + said
        if section:
            prompt += "\n\n" + section
        answer = (state.get("answer") or "").strip()
        if answer:
            prompt += "\n\nThe person you are working for was asked about these failures and answered:\n" + answer
        # Kept in the graph's state, and so in the checkpoint a workflow uploads: masked as it is when it is sent.
        updates.update(prompt=ctx.for_the_coder(prompt), answer="")
        return updates

    # -- finalize: leave the best state, and say what happened ------------------------------------

    async def finalize(state: LoopState) -> dict[str, Any]:
        snapshots = state.get("snapshots", {})
        baseline = snapshots["0"]
        attempts = _attempts(state)
        best = state.get("best")
        final_n = attempts[-1].n if attempts else 0
        # The one outcome nobody may assert: it is recomputed from the checks that were replayed.
        # The attempt that must have passed: the last one, or the one that stands after a review's repair was undone.
        accepted = state.get("accepted")
        proven = accepted if accepted is not None and accepted == best else (best if best == final_n else None)
        gate = _gate(ctx, state, proven)
        terminal, reason = settle(state.get("terminal") or "", state.get("reason") or "", gate)
        flaky_failed = state.get("terminal") == "succeeded" and terminal != "succeeded" and gate is not None and gate.flaky_fails
        if flaky_failed and gate is not None:
            one = len(gate.flaky) == 1
            reason = (
                f"Every check passed, but {', '.join(gate.flaky)} passed only on a second replay (flaky), and "
                f'[gate] flaky = "fail" in contexer.toml does not count {"that" if one else "those"} as passed. '
                + only_a_database_line(next((a for a in attempts if a.n == proven), None))
            ).strip()
        last_replay = 0.0  # the seconds of the one replay this node makes itself

        # Leave the project in the best state that was reached, and never worse than it was found.
        if terminal == "tampered":
            _go_back(ctx, snapshots[str(best if best is not None else 0)])
        elif terminal != "succeeded" and best is not None and (best != final_n or state.get("current") != snapshots[str(best)]):
            _go_back(ctx, snapshots[str(best)])
            if best != final_n:
                ctx.event("revert", f"Restored attempt {best}, the best one reached.")
                _restart_if_dependencies_changed(ctx, snapshots[str(final_n)], snapshots[str(best)])
        elif terminal != "succeeded" and best is None and final_n > 0:
            _go_back(ctx, baseline)
        # The files that hold secrets are in no snapshot: a missing one comes back from its own copy (kept_secrets.py).
        secrets_said, remains, secrets_back = put_back_at_the_end(ctx, state.get("outside_changes", []), state.get("put_back", []))
        if terminal not in ("succeeded", "tampered") and best is None and final_n > 0:
            but = f", except {named(remains)}, which no snapshot holds" if remains else ""
            ctx.event("revert", f"No attempt produced a working app; restored the project as it was{but}.")
        if secrets_said:
            ctx.event("revert", secrets_said, put_back=secrets_back)
        waited_before = ctx.runner.limits.waited
        if terminal != "tampered" and best is not None:
            # On the files that are handed over: did the change happen to fix what was failing before it (COST-10)?
            replay_began = time.monotonic()
            await _replay_stale_once(ctx, state, best, lambda: _start_app(ctx, []))
            last_replay = time.monotonic() - replay_began

        # A run with an earlier check that was failing before it never reads as fully clean, whatever it ends as.
        left = ctx.result(best) if best is not None else ctx.result(final_n)
        if flaky_failed and gate is not None and left is not None:
            # The report and run.json say what the run says: the decision that ended it.
            left.decision = gate.model_copy(update={"regressions": left.decision.regressions})
        already_failing = " ".join(filter(None, [left.decision.stale_line(), left.decision.not_judged_line()])) if left is not None else ""
        if already_failing:
            reason = f"{reason.replace('Every check proven', 'Every other check proven', 1)} {already_failing}".strip()
        # A browser saw a sentence of the goal not hold on the files that are handed over, with a check drafted
        # from the review's note (crew/review_check.py). Something ran and was refuted, so the run does not end
        # as succeeded; nobody approved that check, so it ends for a person to judge, with the check in the reason.
        handed_over = [ReviewNote.model_validate(note) for note in state.get("review", [])]
        # So was a field of the form that loses what is typed into it, by a check code made (graph/other_fields.py).
        refuted = " ".join(filter(None, [lost_line(handed_over), refuted_line(handed_over)]))
        # An earlier check fails on the code as it was found too. Rows the checks stored do that, and so does a migration of
        # this change: code cannot tell them apart. The attempt that proved the goal is kept, and a person decides. The reason
        # says already which check it is, what it saw on both codes and where to look (`not_judged_line`, #370).
        undecided = left if left is not None and left.decision.fails_as_found and terminal == "succeeded" else None
        if refuted and terminal == "succeeded":
            terminal, reason = "needs_human", f"{reason} {refuted}".strip()
        # What a person approved to go from the pages, on the files that are handed over (graph/restyle.py, decision 0008).
        restyled = at_the_end(ctx, state, best) if terminal == "succeeded" else None
        if restyled is not None:
            terminal, reason = "succeeded" if restyled.done else "needs_human", f"{reason} {restyled.line}"
        if undecided is not None:
            terminal = "needs_human"
            why = [*undecided.decision.reasons, undecided.decision.to_judge_line()]
            undecided.decision = undecided.decision.model_copy(update={"outcome": "needs_action", "reasons": why})
        # "Every check proven" is about the checks. What the goal states and no check expects is said next to it.
        left_out = [u.sentence for u in ctx.contract.still_unchecked()] if ctx.contract is not None else []
        # So is what the goal claims and no check can show ("private"), by name: it is worked out, not drafted (#327).
        claims = ctx.contract.unshown_claims() if ctx.contract is not None else []
        left_out += [claim.part for claim in claims]
        if left_out and terminal == "succeeded":
            reason = " ".join([reason, unchecked_line(len(left_out)), *(f"Not checked: {claim.line()}." for claim in claims)]).strip()
        # The same for the parts of the goal that were never checks, because nothing in the app shows them.
        not_shown = ctx.contract.unobservable_lines() if ctx.contract is not None else []
        if not_shown and terminal == "succeeded":
            reason = f"{reason} {unobservable_line(len(not_shown))}".strip()
        # Every check was proven, and nothing more: what the run does not know is said in the same line. The person an
        # earlier check is left to reads it as well.
        caveats = _caveats(state, attempts, best, ctx.settings.turn_timeout) if terminal == "succeeded" or undecided is not None else []
        # And what the checks of the attempt that stands began from, unless a check is named for it already (#366).
        if terminal == "succeeded" and not (state.get("replayed") or {}).get("left") and (began := began_on_left_data(ctx, attempts, best)):
            caveats.append(began)
        # Files the pull request leaves out changed during a turn: the checks may rest on them (#227).
        outside = outside_line(state.get("outside_changes", []))
        if outside and terminal == "succeeded":
            caveats.append(outside)
        elif outside:
            reason = f"{reason} {outside}".strip()
        # And files the change holds, which every check starts from (#354).
        seeded = data_changed_line(_changed_data(ctx, state, best)) if terminal != "tampered" else ""
        if seeded and terminal == "succeeded":
            caveats.append(seeded)
        elif seeded:
            reason = f"{reason} {seeded}".strip()
        if secrets_said and terminal == "succeeded":
            caveats.append(secrets_said)
        elif secrets_said:
            reason = f"{reason} {secrets_said}".strip()
        if ctx.settings.live_servers and terminal == "succeeded":
            caveats += ctx.settings.live_servers
        elif ctx.settings.live_servers:
            reason = f"{reason} {' '.join(ctx.settings.live_servers)}".strip()
        # A service that outlived its command ran as it was: a pass, or a failure, may be about its old code.
        kept = kept_services_line(attempts, best) if terminal != "tampered" else ""
        if kept and terminal == "succeeded":
            caveats.append(kept)
        elif kept:
            reason = f"{reason} {kept}".strip()
        # So may either be about the packages from before the change, when the install failed and the app ran without it.
        uninstalled = left.install_problem if left is not None and terminal != "tampered" else ""
        if uninstalled and terminal == "succeeded":
            caveats.append(uninstalled)
        elif uninstalled and uninstalled not in reason:
            reason = f"{reason} {uninstalled}".strip()
        # Or about the app as somebody who is not signed in sees it, when the sign-in cannot tell that it was refused (#359).
        unsure = left.sign_in_doubt if left is not None and terminal != "tampered" else ""
        if unsure and terminal == "succeeded":
            caveats.append(unsure)
        elif unsure:
            reason = f"{reason} {unsure}".strip()
        # A variable of `.env` the app was not given and its log names: no turn can settle that, and the agent was not told.
        lacks = advice_in(ctx.app_error) or (ctx.app.lacks_of_env() if ctx.app is not None else "")
        if lacks and terminal not in ("succeeded", "tampered") and lacks not in reason:
            reason = f"{reason} {lacks}".strip()
        # What code and the coding agent doubted, beside the result and on a success too (#250, #312). Lines to
        # read: the verdict above was made without them, and stays.
        doubted = state.get("doubted") or {}
        doubts = [rule_doubt_line(doubted, succeeded=terminal == "succeeded", reason=reason), *agent_doubt_lines(attempts)]
        # And a control the goal names that a person sees under other words, on the files that are handed over (#323).
        doubts += renamed_controls(left.contracts) if left is not None else []
        doubts = [line for line in doubts if line] if terminal != "tampered" else []
        if terminal == "succeeded":
            caveats += doubts
        elif doubts:
            reason = f"{reason} {' '.join(doubts)}".strip()
        if restyled is not None and restyled.caveat:
            caveats.append(restyled.caveat)
        if caveats:
            reason = f"{reason} {' '.join(caveats)}".strip()
        # The Diagnoser's last lead doubted the check: a person reads that beside the failure. It is a model's
        # word and is said to be; it changed nothing of the verdict above.
        doubt = doubted_check(state)
        if doubt and terminal not in ("succeeded", "tampered"):
            reason = f"{reason} {doubt_line(masked_for_agent(doubt, ctx.secrets()))}".strip()
        # A run that did not pass leaves one attempt's files: which one is said wherever the reason is read
        # (the summary, the commit message, the pull request), unless the reason names it already (#309).
        if terminal not in ("succeeded", "tampered") and best is not None and final_n > 1:
            which = kept_words(best, final_n)
            if which not in reason:
                reason = f"{reason} The files left are attempt {best}'s ({which}).".strip()
            # The run did not end on the attempt that did most for the goal: said, with what was held against it (#370).
            reason = f"{reason} {proved_more_line(ctx, [a.n for a in attempts], best)}".strip()

        if ctx.pending_correction:
            ctx.event("strategy", "The run ended before the correction could be applied.")
        # The guard looked after each turn. The app's own code ran after that (its server, its install scripts, the
        # review's commands) and could have rewritten what defines done; whatever it changed is put back now.
        late = ctx.guard.restore_if_changed() if ctx.guard is not None else []
        if late:
            # The same ending as a change found after a turn: what was proven was proven against other rules.
            ctx.event("strategy", f"Files that define done were changed after the agent's turn and were put back: {', '.join(late)}")
            terminal, caveats = "tampered", []
            reason = f"Files that define done were changed while the app ran and were put back: {', '.join(late)}. {secrets_said}".strip()

        end = snapshots.get(str(best), baseline) if best is not None else ctx.shadow.snapshot()
        outcome = _outcome(ctx, state, attempts)
        outcome.terminal, outcome.reason = terminal, reason  # type: ignore[assignment]
        outcome.caveats = caveats
        # The checks passed and the run's own review says a sentence of the goal is not met: said, never decided (#314).
        outcome.disputed = disputed(outcome.review) if terminal == "succeeded" else ""
        outcome.outside_changes = list(state.get("outside_changes", []))
        outcome.best_attempt = best
        outcome.look = look_summary(ctx, state, best if best is not None else final_n)
        if outcome.look is not None:
            outcome.look.restyle = what_became_of_it(ctx, best)
        outcome.approved_hash = state.get("approved_hash") or ""
        outcome.doubted_checks = {label: str(seen.get("fact") or "") for label, seen in doubted.items()}
        outcome.unchecked = left_out
        # For which reading of the goal all of the above is, whether a person said so, and what else was assumed (#371).
        outcome.narrowed = open_readings(ctx.contract) if ctx.contract is not None else []
        outcome.approved_readings = settled_readings(ctx.contract) if ctx.contract is not None else []
        outcome.assumed = ctx.assumed(state)
        outcome.unused_fields = [*_unused_lines(ctx, state, best), *state.get("tried_fields", [])]
        outcome.note_repair = _note_repair(ctx, state, attempts, best)
        outcome.read_first = to_read(outcome.review, outcome.look, outcome.note_repair) if terminal == "succeeded" else []
        # What was flagged in the checks the run was built against, as the approval showed it (#312).
        outcome.approved_flags = approval_flags(ctx.contract, state.get("drafted_seen")) if ctx.contract is not None else []
        outcome.approved_cannot_pass = cannot_pass(ctx.contract) if ctx.contract is not None else []
        outcome.unobservable = not_shown
        outcome.final = left
        if left is not None:
            outcome.stale, outcome.regressions = list(left.decision.stale), dict(left.decision.regressions)
            outcome.not_judged = list(left.decision.not_judged)
        outcome.not_judged_since = left_unjudged(state, ctx.run.run_id, left)
        outcome.diff = ctx.shadow.diff(baseline, end)
        outcome.changed_files = ctx.shadow.changed_paths(baseline, end)
        outcome.created_files = ctx.shadow.created_paths(baseline, end)
        outcome.duration_seconds = ctx.elapsed()
        if last_replay >= 0.05:
            outcome.phases["replays"] = round(outcome.phases.get("replays", 0.0) + last_replay, 3)
        # What that replay waited on the app's rate limit is not in the state yet: this node ends the run (#302).
        outcome.limit_waits = with_wait(outcome.limit_waits, "finalize", ctx.runner.limits.waited - waited_before) or outcome.limit_waits
        write_run_evidence(ctx.project, outcome, ctx.run)
        ctx.outcome = outcome
        ctx.detail(
            "end",
            run_id=outcome.run_id,
            terminal=terminal,
            reason=reason,
            attempts=len(attempts),
            best_attempt=best,
            cost_usd=outcome.cost_usd,
            crew_cost_usd=outcome.crew_cost_usd,
            seconds=round(outcome.duration_seconds, 1),
            phases={name: round(seconds, 1) for name, seconds in outcome.phases.items()},
            review_notes=len(outcome.review),
            caveats=caveats,
        )
        drop_when_as_before(ctx)
        return {"terminal": terminal, "reason": reason, "elapsed": outcome.duration_seconds}

    nodes: dict[str, Node] = {
        "intent": intent,
        "reading": reading,
        "approve": approve,
        "plan": plan,
        "baseline": baseline,
        "coder_turn": coder_turn,
        "guard_snapshot": guard_snapshot,
        "ensure_app": ensure_app,
        "test": test,
        "score": score_attempt,
        "review": review_node,
        "triage": triage_node,
        "ask_user": ask_user,
        "diagnose": diagnose_node,
        "finalize": finalize,
    }
    return {name: _mirrored(ctx, node) for name, node in nodes.items()}


def _mirrored(ctx: RunContext, node: Node) -> Node:
    """Keep a copy of the state as each node leaves it: a stopped run is reported from that copy."""

    async def run(state: LoopState) -> dict[str, Any]:
        ctx.mirror = dict(state)
        measure_whatever_is_set(ctx)  # a run that replaces how the pages look, whatever `[look] mode` says
        began = time.monotonic()
        # The pause between checks this run learned from the app's rate limit: the runner has it, and a run
        # resumed in another process gets it back from the state (#302).
        limits = ctx.runner.limits
        limits.pace = max(limits.pace, state.get("check_pace", 0.0))
        if ctx.app is None:  # the same for an install that did not work yet
            ctx.needs_install = state.get("needs_install", False)
        waited, pace = limits.waited, limits.pace
        updates = await node(state)
        phases = with_phase(state.get("phases") or {}, node.__name__, time.monotonic() - began)
        if node.__name__ == "baseline" and not _baseline_worked(updates):
            phases = None  # no earlier check to replay and no command to run: a phase that did not happen is absent
        if phases is not None:  # where the run's time went (#261); a node that is no phase adds nothing
            updates = {**updates, "phases": phases}
        waits = with_wait(state.get("limit_waits") or {}, node.__name__, limits.waited - waited)
        if waits is not None:  # what of that time was waiting for the app's rate limit
            updates = {**updates, "limit_waits": waits}
        if limits.pace > pace:
            updates = {**updates, "check_pace": limits.pace}
            ctx.event(
                "strategy",
                f"The app limited the replay's requests (429): {limits.why}. From here on this run waits up to "
                f"{limits.pace:g} s between checks, so its replays stay under the limit. To set that pause yourself, "
                "use [checks] pause in contexer.toml (seconds).",
                pace=limits.pace,
            )
        due = ctx.app.needs_install if ctx.app is not None else ctx.needs_install
        if due != state.get("needs_install", False):
            updates = {**updates, "needs_install": due}
        ctx.mirror.update(updates)
        return updates

    run.__name__ = node.__name__
    return run


def _baseline_worked(updates: dict[str, Any]) -> bool:
    """Whether the baseline node replayed an earlier check or ran a project command, by what it returned."""
    return bool(updates.get("baseline")) or any(ran.get("status") != "not_run" for ran in updates.get("baseline_commands") or [])


# -- helpers ----------------------------------------------------------------------------------------------


async def _outside_changes(
    ctx: RunContext, before: dict[str, str] | None, changed: list[str], back: list[str], snapshot: str, ignored: bool = False
) -> list[str]:
    """What the coding turn changed that no snapshot holds (#227), and what was put ``back``: a server at ``--url`` that
    reloaded during the turn may still run without that file, and the checks would pass on it. A link to another folder
    that the turn made is one of them: the app reads what is behind it.

    A turn that changed a dependency file is expected to reinstall, and a clean install does the same: its
    changes in ``node_modules`` are not counted. Env files always are, and databases that ``snapshot``, the one after the
    turn, does not hold: one that is kept in git is in the commit (#399). ``ignored``: and every other file git
    ignores, for a turn that a model's note had a part in (crew/model_notes.py).
    """
    if before is None:  # the run was stopped between the turn and here: only the copy of the secret files can tell
        moved = [*changed_since_the_start(ctx), *changed_inside(ctx)]
    else:
        after = await asyncio.to_thread(fingerprint, ctx.project) | ctx.shadow.repositories()
        moved = changed_outside(before, {**after, **(await asyncio.to_thread(_ignored, ctx) if ignored else {})})
        if moved:
            _files_changed(ctx)  # this turn's, not the run's list: an app reads its .env and its packages when it starts
    moved = sorted({*moved, *back})
    if DEPENDENCY_FILES & {Path(p).name for p in changed}:
        moved = [path for path in moved if "node_modules/" not in path]
    if any(map(is_database, moved)):
        held = ctx.shadow.files(snapshot) | (set(changed) - ctx.shadow.paths(snapshot))  # one the turn deleted is in the diff
        moved = [path for path in moved if not is_database(path) or path not in held]
    if moved:
        ctx.event("strategy", f"Changed in this turn and held by no snapshot, diff or commit: {', '.join(moved[:6])}")
    return moved


def _ignored(ctx: RunContext) -> dict[str, str]:
    try:
        return ignored_files(ctx.project, ctx.shadow.ignored())
    except SnapshotError:  # git cannot say: the files that hold secrets and the databases are named all the same
        return {}


def _config_as_kept(ctx: RunContext) -> bytes | None:
    """``contexer.toml`` as this run reads it: the guard's copy, or the file when the run has no guard. None: there is none."""
    if ctx.guard is not None:
        return ctx.guard.saved.get(CONFIG_FILE)
    try:
        return (ctx.project / CONFIG_FILE).read_bytes()
    except OSError:
        return None


def _files_changed(ctx: RunContext) -> None:
    """Files changed under the app: what it answers from here may be the files it was started on, until it is started again (#341)."""
    if ctx.app is not None:
        ctx.app.files_changed = True


def _go_back(ctx: RunContext, snapshot: str) -> None:
    """Put the project's files back to ``snapshot``, under an app that runs others."""
    ctx.shadow.restore(snapshot)
    _files_changed(ctx)


def _back_to(ctx: RunContext, snapshot: str) -> None:
    """``_go_back``, and only when the files are not those of ``snapshot`` already: most commands write none."""
    if ctx.shadow.changed_paths(snapshot, ctx.shadow.snapshot()):
        _go_back(ctx, snapshot)


def _restart_on_changed_files(ctx: RunContext, app: RunningApp) -> None:
    """Start again what Contexer started, on the files as they are now, with an install when one is due (#341).

    A server that reads its files when it starts, or lost track of them, fails a right change and passes a check
    the change broke.
    """
    _restart(ctx, app, "on the changed files")


def _start_app(ctx: RunContext, changed: list[str]) -> str | None:
    """Start the app, or refresh it for the files that changed. Returns why it did not start, or None."""
    ctx.app_is_new = False
    dependencies_changed = bool(DEPENDENCY_FILES & {Path(p).name for p in changed})
    try:
        if ctx.app is None:
            ctx.needs_install = ctx.needs_install or dependencies_changed
            ctx.app = ctx.stack.enter_context(
                open_app(
                    ctx.project,
                    ctx.url,
                    log_path=ctx.run.server_log,
                    on_status=lambda m: ctx.event("app", m),
                    started=ctx.services_started,
                    needs_install=ctx.needs_install,
                    were_files=ctx.were_files,
                )
            )
            ctx.needs_install = False
        else:
            app = ctx.app
            if app.server is not None and dependencies_changed:
                app.needs_install = app.files_changed = True
            # `needs_install` alone is an app that runs though its install failed: the next change makes it again.
            if app.is_stale():
                _restart_on_changed_files(ctx, app)
            else:
                app.ensure_running()
                app.files_changed = False  # files that are served as they are, or an app a person runs: there is nothing to start again
                app.tell_doubt()
                return _started(ctx, new=False)
    except AppStartError as exc:
        ctx.event("app", f"The app did not start: {exc}", app_log=exc.printed, **({"advice": exc.advice} if exc.advice else {}))
        ctx.needs_install = ctx.needs_install and not exc.installed
        ctx.app_error = str(exc)
        ctx.service_error, ctx.service_fix = (str(exc), exc.fix) if isinstance(exc, ServiceStartError) else ("", "")
        return for_an_agent(f"{exc}\n{exc.log_tail}").strip()  # it goes into the next prompt
    except _NOT_STARTED as exc:  # restart failures (DevServerError) carry the install/server log
        ctx.event("app", f"The app did not restart: {exc}", app_log=getattr(exc, "printed", ""))
        return f"{exc}\n{getattr(exc, 'log_tail', '')}".strip()
    return _started(ctx, new=True)


def _start_to_look(ctx: RunContext, changed: list[str]) -> str | None:
    """``_start_app`` where nobody needs the app but to look at it. Why it does not run, or None.

    A start that fails is forgotten: the run goes on as one that looks at nothing, and the first turn may be the one that
    makes the app start. No install is made for it either: the first replay may need another, and it writes files.
    """
    config = ctx.config()
    if not ctx.url and (ctx.needs_install or installs_first(ctx.project, config.app if config is not None else AppSettings())):
        return "its dependencies are not installed, and that is not done only to look at it"
    why = _start_app(ctx, changed)
    if why is not None:
        ctx.app_error = ctx.service_error = ""
    return why


async def _run_as_for_a_replay(ctx: RunContext) -> str:
    """Start the app where it does not run on the files as they are, and sign in to it, for pages that are opened with no replay
    before them. Why that did not work, or ''."""
    problem = _start_app(ctx, [])
    if problem is not None:
        return f"the app did not start ({problem.strip().splitlines()[0].rstrip('.')})" if problem.strip() else "the app did not start"
    ctx.signed_in_checked = False  # an app that was started since may have forgotten who was signed in
    return "the [auth] sign-in did not work" if await _sign_in_problem(ctx) is not None else ""


def _started(ctx: RunContext, *, new: bool) -> None:
    """The app runs. ``new``: it was started for this, and no other attempt was replayed on it."""
    ctx.app_error = ctx.service_error = ""
    ctx.app_is_new = new


def _service_problem(ctx: RunContext) -> str | None:
    """Why a service the app needs (``[[app.services]]``) is not running, or None. Asked before anything is spent.

    An app that does not start may be one the first coding turn is to make, so a run goes on without it. A
    service that does not get ready is not that: it is a command the person wrote, no coding turn is asked to
    repair it, and every check would fail for want of it with errors that look like bugs in the app (#264).
    The start is tried once: a service that was not ready is not waited for again.
    """
    config = ctx.config()
    if ctx.url or config is None or not config.app.services:
        return None
    if ctx.app is None and not ctx.service_error:
        _start_app(ctx, [])
    if not ctx.service_error:
        return None
    return (
        f"{ctx.service_error.rstrip('.')}. Nothing was built and nothing was spent on the coding agent. {ctx.service_fix}"
    )


def _routes_problem(ctx: RunContext) -> str | None:
    """Why a route of ``[checks.routes]`` cannot be used, or None. No replay runs without it, whatever is built (#265)."""
    config = ctx.config()
    if config is None or not config.checks.routes:
        return None
    problem = VerificationSession(ctx.project, ctx.run, config=config).routes_error
    if problem is None:
        return None
    return (
        f"{problem.rstrip('.')}. Nothing was built and nothing was spent on the coding agent. Without the route the "
        "request would go to the live service, so no check is replayed. Fix the route or its fixture file, then run again."
    )


_HOW_TO_START = "say how to start the app with `[app] start` in contexer.toml, or run Contexer in the app's folder"


def _why_no_app(ctx: RunContext) -> str:
    """Why no app runs, in one line, when starting one was tried and failed; '' when one runs or none was tried."""
    lines = ctx.app_error.strip().splitlines() if ctx.app is None else []
    return lines[0].rstrip(".") if lines else ""


def _no_app_note(ctx: RunContext) -> str:
    """What a person approving checks is told when nothing could be started, or ''.

    The run goes on if they approve: the goal may be an app that does not exist yet, which the first coding
    turn creates. Code cannot tell that from Contexer started in the wrong folder, so it is said, not decided.
    """
    why = _why_no_app(ctx)
    if not why:
        return ""
    return (
        f"No app could be started here ({why}), so these checks were drafted from the goal alone and cannot be replayed "
        "until the first coding turn has made an app that starts. If the app exists already, answer n, then "
        f"{_HOW_TO_START}."
    )


def _no_check_tests_the_goal(ctx: RunContext, parts: list[str], state: LoopState) -> str:
    """The reason a run ends with when no check tests its goal, in the form ``_sign_in_problem`` uses.

    Where no app could be started either, it says so and how to start one: checks drafted from the goal
    alone for an app that does not start could not have been replayed.
    """
    then = _nothing_was_built(state)
    why = _why_no_app(ctx)
    if why:
        then = f"{then} No app could be started here either ({why}), so a check drafted from the goal alone could not have been replayed: {_HOW_TO_START}."
    return cannot_observe(parts, then)


def _nothing_was_built(state: LoopState) -> str:
    return "Nothing was built and nothing was spent on the coding agent." if state.get("n", 0) == 0 else ""


def _the_same_for_any_goal(ctx: RunContext, contract: Contract, why: str, state: LoopState) -> str:
    """The reason a run ends with when its one check is a page load that would be there for whatever goal (#538)."""
    then = f"Add a check for the goal to {ctx.store.path_for(contract.id)}, or say in the goal what is to be seen on the page."
    return " ".join(part for part in (f"{why[0].upper()}{why[1:]}.", _nothing_was_built(state), then) if part)


async def _before_spending_problem(ctx: RunContext) -> str | None:
    """Why the run cannot check anything whatever the coding agent does, or None: a service, the sign-in, the reset, the port."""
    return _service_problem(ctx) or _routes_problem(ctx) or await _sign_in_problem(ctx) or await _reset_problem(ctx) or _env_problem(ctx) or _port_problem(ctx)


def _port_problem(ctx: RunContext) -> str | None:
    """Why the app could not start, when that is a port that is taken, or None. No first turn makes an app that starts there.

    Only what an earlier start of this run found (the baseline, the sign-in, the reset, ``_env_problem``): nothing is started here.
    """
    if ctx.app is not None or not port_held(ctx.app_error):
        return None
    return _nothing_spent(f"The app did not start: {ctx.app_error}")


def _nothing_spent(why: str) -> str:
    return f"{why.rstrip('.')}. Nothing was built and nothing was spent on the coding agent."


def _env_problem(ctx: RunContext) -> str | None:
    """Why the app could not start, when it names a variable of ``.env`` that it was not given (``[app] pass_env``), or
    None. Only a person can settle that: contexer.toml is closed to the coding agent. So where ``.env`` holds a name the app
    is not given, the app is started once before a turn is paid for."""
    config = ctx.config()
    if ctx.url or ctx.app is not None or config is None or config.app.pass_env:
        return None
    if not ctx.app_error and held_back() and not is_files(ctx.project, config.app):
        _start_app(ctx, [])
    if ctx.app is not None or not advice_in(ctx.app_error):
        return None
    return f"The app did not start: {ctx.app_error.rstrip('.')}. Nothing was built and nothing was spent on the coding agent."


async def _reset_problem(ctx: RunContext) -> str | None:
    """Why ``[app] reset`` does not work on the app as it is now, or None. Run once, before anything is spent.

    A reset that cannot work fails before every check whatever the coding agent changes: seen with a
    script that did not exist, three paid turns, the reset run 21 times and the run ending "Needs human"
    (REL-26). Without a reset, or when nothing runs yet, there is nothing to run.
    """
    if ctx.reset_checked:
        return None
    ctx.reset_checked = True
    session = VerificationSession(ctx.project, ctx.run, config=ctx.config())
    if not session.reset or _start_app(ctx, []) is not None or ctx.app is None:
        return None
    problem = await session.put_data_back(ctx.app)
    if problem is None:
        return None
    return (
        f"The [app] reset in contexer.toml does not work: {problem}. Nothing was built and nothing was spent "
        "on the coding agent. Fix the reset command and run again; if the coding agent is to build what it runs "
        "(a script, a route), remove `reset` for this run and add it back once it exists."
    )


async def _sign_in_problem(ctx: RunContext) -> str | None:
    """Why Contexer cannot sign in to the app as it is now, or None. Asked once, before anything is spent.

    A run whose ``[auth]`` steps do not work cannot check anything, and no coding agent can repair that:
    the steps and the test account are the person's. Without ``[auth]``, or when nothing runs yet, there
    is nothing to ask.
    """
    if ctx.signed_in_checked:
        return None
    ctx.signed_in_checked = True
    session = VerificationSession(ctx.project, ctx.run, config=ctx.config())
    if session.auth is None or _start_app(ctx, []) is not None or ctx.app is None:
        return None
    ctx.signed_in_state = await session.signed_in_state(ctx.app)
    if session.sign_in_error is None:
        ctx.signed_in_before = True
        return None
    if session.no_browser:
        return _nothing_spent(session.no_browser)
    said = (
        f"Could not sign in with the [auth] flow in contexer.toml: {session.sign_in_error}. Nothing was built and "
        f"nothing was spent on the coding agent. {session.sign_in_advice}"
    )
    return said + (" What the browser showed: sign-in.jpg in the run folder." if session.sign_in_screenshot is not None else "")


def _sign_in_changed(ctx: RunContext, before: str, now: str) -> list[str]:
    """The files that differ between two snapshots and name the sign-in (``facts.py: sign_in_files``); none without an ``[auth]``."""
    config = ctx.config()
    if config is None or config.auth is None:
        return []
    return sign_in_files(ctx.shadow.changed_paths(before, now), ctx.shadow.diff(before, now), config.auth)


def _judge_sign_in(ctx: RunContext, state: LoopState, result: RunResult, auth: AuthSettings) -> None:
    """Say on ``result`` whether its failed sign-in is held against the change: by the files the change touched.

    The change is everything since the project as it was found, where the same steps signed in. When it
    touched a file that names the sign-in (``facts.py: sign_in_files``) the result stays the error the coding
    agent is shown, with those files named. When it touched none, the attempt could not be checked: the
    decision says so as needs action, and ``score`` ends the run with no repair turn.
    """
    snapshots = state.get("snapshots", {})
    before, now = snapshots.get("0"), snapshots.get(str(state["n"]))
    if before is None or now is None:
        return  # nothing to compare: it stays a failure, as before
    changed = ctx.shadow.changed_paths(before, now)
    result.sign_in_touched = sign_in_files(changed, ctx.shadow.diff(before, now), auth)
    reason = could_not_sign_in(result, signed_in_before=True)
    if reason:
        result.decision = result.told(GateDecision(outcome="needs_action", reasons=[reason]))
    elif result.decision.reasons:
        shown = ", ".join(result.sign_in_touched[:5]) + (f" and {len(result.sign_in_touched) - 5} more" if len(result.sign_in_touched) > 5 else "")
        result.decision.reasons[0] += (
            f" The same steps signed in before the first turn, and the change touched what names the sign-in ({shown}), "
            "so this counts against the change."
        )


async def _grounding(ctx: RunContext, goal: str = "", *, data_is_back: bool = False) -> Grounding:
    """What the app shows now (its roles, labels, placeholders and test ids) and the pages that was read on.

    Checks drafted without it invent names, and a coding agent told to make them pass renames the app to
    fit. With it, the checks use the names that are there. The app is read signed in when ``[auth]`` is
    configured, and the pages the goal names, by path or by the name of a link, are read too
    (``gate/grounding.py``): a goal about "the opportunities page" is not drafted from the landing page.
    Nothing was read when the app does not run yet.
    """
    if _start_app(ctx, []) is not None or ctx.app is None:
        ctx.event("app", "Nothing runs yet, so the checks are drafted from the goal alone.")
        return Grounding()
    session = VerificationSession(ctx.project, ctx.run, config=ctx.config())
    try:
        # The sign-in worked a moment ago (`_sign_in_problem`); one that fails now is said, and nothing is read signed out.
        session.sign_in_tries = SIGN_IN_TRIES if ctx.signed_in_before else 1
        await session.observe_to_draft(ctx.app, data_is_back=data_is_back)
    except Exception as exc:  # a page that will not load must not stop the drafting
        ctx.event("app", f"The app could not be read before drafting: {exc}")
        return Grounding()
    return await read_goal_pages(session, ctx.app, goal)


def _changed_data(ctx: RunContext, state: LoopState, best: int | None) -> list[str]:
    """The files with the checks' starting data that differ between the project as it was found and the attempt that is kept."""
    snapshots = state.get("snapshots", {})
    if best is None or str(best) not in snapshots or "0" not in snapshots:
        return []
    try:
        settings = load_project_config(ctx.project).app
    except ProjectConfigError:
        return []
    named = data_files(ctx.project, settings.reset, settings.data)
    return [path for path in ctx.shadow.changed_paths(snapshots["0"], snapshots[str(best)]) if path in named] if named else []


def _start_data(ctx: RunContext) -> tuple[str, list[str]]:
    """For the Intent agent: what ``[app] reset`` and ``[app.data]`` put back before a check, and the names a check may give.

    Empty when nothing is configured.
    """
    try:
        settings = load_project_config(ctx.project).app
    except ProjectConfigError:
        return "", []
    return starting_data(ctx.project, settings.reset, settings.data), list(settings.data)


def _stored_contract(ctx: RunContext, contract_id: str) -> Contract | None:
    """The contract as the project has it; or, when it was handed to the run and never saved there, that one.

    A caller that keeps its contracts elsewhere (the benchmark does) hands one over as an object, and the
    run uses it as given.
    """
    if contract_id and ctx.store.exists(contract_id):
        return ctx.store.load(contract_id)
    if ctx.contract is not None and ctx.contract.id == contract_id:
        return ctx.contract
    return None


def _one_more_turn(ctx: RunContext, state: LoopState, prompt: str) -> dict[str, Any]:
    """The one coding turn that may be spent on work that passed, sent ``prompt``; {} when it is used up or cannot be paid for."""
    cost = state.get("cost_usd", 0.0)
    # Both budgets, as `coder_turn` asks them: a turn it would refuse ends the run, and the pass with it.
    budget_left = (ctx.settings.budget_usd is None or ctx.settings.budget_usd - cost > 0) and not ctx.spent(cost)
    n, spent = state["n"], state.get("review_repairs", 0)
    rounds = n - hung_turns(_attempts(state))
    if spent >= MAX_REVIEW_REPAIRS or rounds > ctx.settings.max_repair_rounds or not budget_left or ctx.elapsed() >= ctx.settings.wall_clock:
        return {}
    fresh = not state.get("session_id")
    restyle = restyle_of(ctx.contract)
    if fresh and restyle is not None:  # a session that never heard which look was approved
        prompt = f"{prompt}\n\n{restyle_brief(restyle)}"
    # Not a failure: the pass is set aside for one turn, and comes back if that turn breaks anything.
    return {"terminal": "", "reason": "", "review_repairs": spent + 1, "review_passed": n, "prompt": prompt, "fresh": fresh}


def _past_its_bounds(ctx: RunContext, state: LoopState, snapshot: str, changed: list[str]) -> str:
    """Why the turn that a model's notes had a part in is undone before anything of it is run, or '' (crew/model_notes.py).

    One for a double click that sends twice has the same bounds, but that one beside the looks may change any page or style file (#630).
    """
    accepted, snapshots = state.get("review_passed"), state.get("snapshots", {})
    backed = blocking_notes([ReviewNote.model_validate(note) for note in state.get("review", [])])
    for_a_press = spent_on_advice(state) and any(note.source == "press" for note in backed)
    if accepted is None or not (state.get("note_repair") or for_a_press):
        return ""
    passed = snapshots[str(accepted)]
    # All of it, as for the review's scans: they look for a secret in it. With every line, for a table is made over many.
    change = ctx.shadow.diff(passed, snapshot, max_chars=None, whole=True)
    return out_of_bounds(change, changed, ctx.shadow.changed_paths(snapshots["0"], passed), backed)


def _note_repair(ctx: RunContext, state: LoopState, attempts: list[Attempt], best: int | None) -> NoteRepair | None:
    """What became of the turn that a model's notes had a part in, for the record of the run; None when none was made or kept."""
    kept = state.get("note_repair") or {}
    turn = next((a for a in attempts if a.n == kept.get("n")), None)
    if turn is None:
        return None
    became = "undone" if turn.reverted_to is not None else "changed" if turn.changed_files else "unchanged"
    if became == "changed" and best != turn.n:
        return None
    files = turn.changed_files if became == "changed" else []
    work = ctx.shadow.changed_paths(state["snapshots"]["0"], state["snapshots"][str(state.get("review_passed"))]) if files else []
    return NoteRepair(
        attempt=turn.n,
        notes=[AskedNote.model_validate(note) for note in kept["asked"]],
        became=became,
        files=files,
        outside=[path for path in files if path not in work],
        why=turn.note or ("It changed no file that a snapshot holds." if became == "unchanged" else ""),
        read_again=bool(kept.get("read_again")),
        agent_says=one_line(turn.agent.summary, _AGENT_SAYS) if became != "undone" else "",
    )


def _job_prompt(ctx: RunContext, contract: Contract, state: LoopState, correction: str) -> str:
    """The whole job: for a first turn, or restated after a correction changed it in the middle of a run. Masked."""
    if state.get("n", 0) > 0:
        restated = restated_prompt(contract, ctx.others, correction or "The checks changed.", start=ctx.app_start())
        return ctx.for_the_coder(with_style(ctx, state, restated))
    prompt = implement_prompt(contract, ctx.repo, ctx.others, start=ctx.app_start())
    if correction:
        prompt += f"\n\nA correction from the person you are working for:\n{correction.strip()}"
    return ctx.for_the_coder(with_style(ctx, state, prompt))


def _never_passed(ctx: RunContext, state: LoopState, found: dict[str, Any], cannot: set[str], causes: str) -> dict[str, Any]:
    """Settle the contracts that never passed by the baseline ``found``, and say it once (#319, ``facts.py: take_up``).

    ``cannot`` are the ones that cannot be replayed in this project, and ``causes`` says why checks did not pass.
    One whose checks all pass is an earlier contract from now on: its note goes. The coding agent's instruction was
    written before any of this was known, so what is guarded is added to it.
    """
    unbuilt = [c for c in ctx.unbuilt if found["ran"] or c.id in cannot]
    if not unbuilt:
        return {}
    failed = {c.id: [label for label in check_labels(c) if label not in found["passed"]] for c in unbuilt}
    if any(failed.values()):
        found["never_passed"] = [label for labels in failed.values() for label in labels]
    whole = [c for c in unbuilt if check_labels(c) and not failed[c.id]]
    if whole:
        ctx.event("strategy", now_earlier_line(whole))
        unrecorded = note_passed(ctx.project, whole)
        if unrecorded:
            ctx.event("strategy", unrecorded)
    # One of this run's own goal was named when the run approved its checks or began.
    goal = _contract(ctx).goal.split()
    said = [c for c in unbuilt if c not in whole and (c.goal.split() != goal or len(failed[c.id]) < len(check_labels(c)))]
    if said:
        line = not_a_promise_line(said, [label for c in said for label in failed[c.id]], causes)
        ctx.event("strategy", line, never_passed=[c.id for c in said])
    guarded = take_up(ctx, found)
    return {"prompt": ctx.for_the_coder(f"{state['prompt']}\n\n{must_keep(guarded)}")} if guarded else {}


async def _replay_alone(
    ctx: RunContext, contract: Contract, check: Check, folder: str, why: str, say: str, on_judged: Judged | None = None,
    before_step: BeforeStep | None = None, twice: TwoPresses | None = None,
) -> CheckResult | None:  # fmt: skip
    """One replay of a check that is no part of the contract, on the files the review read; None when the app does not run.

    ``say`` is told once the app runs: before that nothing is replayed. ``on_judged`` is called with the page the check ended on,
    ``before_step`` with the page each step is taken on. ``twice`` makes one step a double click, and it is replayed once only.
    """
    # A project command, or a test, may have changed them since.
    if _start_app(ctx, []) is not None or ctx.app is None:
        return None
    if say:
        ctx.event("phase-quiet", say, actor="chromium")
    runner = copy.copy(ctx.runner) if ctx.runner is not None else CheckRunner()
    if on_judged is not None:
        runner.on_judged = on_judged
    runner.before_step = before_step
    runner.twice, runner.replay_failed = twice, runner.replay_failed and twice is None
    runner.names_anew = False  # the two are given a page, and look for the names the check has
    where = RunDir(run_id=f"{ctx.run.run_id}/{folder}", path=ctx.run.path / folder)
    where.path.mkdir(parents=True, exist_ok=True)
    session = VerificationSession(ctx.project, where, verifier=Verifier(llm_provider=None, runner=runner), config=ctx.config())
    criterion = AcceptanceCriterion(id=folder, description=why, verification_method="interactive_test", check=check)
    one = Contract(id=folder, goal=contract.goal, criteria=[criterion])
    replayed = await session.verify(ctx.app, [one], require_approval=False, judged_policy=ctx.settings.judged_policy)
    results = [r.check_result for outcome in replayed.contracts for r in (outcome.verification.criteria_results if outcome.verification else [])]
    return results[0] if results else None


def _unused_lines(ctx: RunContext, state: LoopState, best: int | None) -> list[str]:
    """The fields no check fills, said of the form that has none for them where the attempt that stands was compared (#509)."""
    if best is None or state.get("compared_on") != best:
        return ctx.contract.unused_lines() if ctx.contract is not None else []
    return [*filter(None, [state.get("no_field")]), *state.get("unused_now", [])]


def _page_mask(ctx: RunContext) -> Callable[[str], str]:
    return ctx.runner.masker(ctx.app.url if ctx.app is not None else "") if ctx.runner is not None else CheckRunner().masker()


def _with_checks(contract: Contract) -> list[tuple[str, Check]]:
    return [(c.id, c.check) for c in contract.criteria if c.check is not None]


async def _what_the_form_lacks(ctx: RunContext, state: LoopState, contract: Contract) -> dict[str, Any]:
    """What the form the checks open has no field for (``contract/leftout.py``). It is only opened, and nothing is saved in it."""
    unused = contract.still_unused()
    way = way_in(contract.goal, _with_checks(contract)) if unused else None
    if way is None or ctx.elapsed() >= ctx.settings.wall_clock:
        return {}
    opened_from, built = "", None

    async def before(step: int, page: Any) -> None:
        nonlocal opened_from
        if step == len(way.opens):
            opened_from = page.url

    async def read(_id: str, _check: Check, page: Any, _folder: Path | None) -> None:
        nonlocal built
        built = await form_as_built(page, way, opened_from)

    say = "Opening the form to see which values it has fields for"
    await _replay_alone(ctx, contract, opens_it(way), OTHER_FIELDS_FOLDER, "The form that the checks open", say, read, before)
    compared = compare(contract.goal, way, built, unused, state.get("drafted_seen"))
    if line := compared.sentence(_page_mask(ctx)):
        ctx.event("strategy", line)
    return {"compared_on": state["n"], "no_field": line, "unused_now": unused_lines(compared.untold)}


def _sight_notes(ctx: RunContext, n: int, contract: Contract) -> list[ReviewNote]:
    """Where the messages stand that the run's own checks waited for. Not an earlier goal's: this change may not touch them."""
    result = ctx.result(n)
    own = [outcome.verification for outcome in result.contracts if outcome.contract.id == contract.id] if result is not None else []
    checks = [r.check_result for one in own if one is not None for r in one.criteria_results if r.check_result is not None]
    return out_of_sight_notes(checks)


async def _data_put_back(ctx: RunContext) -> str | None:
    """Run ``[app] reset`` after a replay that stored what the next one must not find. Why it failed, or None."""
    return await VerificationSession(ctx.project, ctx.run, config=ctx.config()).put_data_back(ctx.app) if ctx.app is not None else None


async def _double_press(ctx: RunContext, state: LoopState, contract: Contract, found: Any) -> dict[str, Any]:
    """Replay one check that saves a form with its last press as a double click (``double_press.py``).

    When that sends the form twice, the same check is replayed with one press, and what the page shows after each is compared. Where it
    differs, one more replay with one press shows whether the page differs by itself: only when it does not, the note asks for the one
    repair of the review. After that repair the same check is taken, and a form still sent
    twice is a note for a person: no second turn is made, and a pass is none the less one. Without an ``[app] reset`` nothing is tried.
    """
    if not (ctx.settings.double_click and double_click(ctx.project)):
        return {}
    repaired, before = state.get("review_passed") is not None, state.get("double_press") or {}
    config, result, cost = ctx.config(), ctx.result(state["n"]), state.get("cost_usd", 0.0)
    own = [outcome.verification for outcome in result.contracts if outcome.contract.id == contract.id] if result is not None else []
    results = {row.criterion_id: row.check_result for one in own if one is not None for row in one.criteria_results}
    picked = to_press(contract.goal, [(cid, check, results.get(cid)) for cid, check in _with_checks(contract)], only=before.get("check", ""))
    again = repaired and before.get("twice") is not False  # known or not before it: it is not new with the turn, and is for a person
    # A repair that was paid for is looked at whatever it left of the budget: a replay costs none.
    no_money = not before and (bool(ctx.spent(cost)) or (ctx.settings.budget_usd is not None and ctx.settings.budget_usd <= cost))

    def time_for(replays: int) -> bool:
        return ctx.settings.wall_clock - ctx.elapsed() >= replays * LEAST_SECONDS

    if picked is None or no_money or config is None or not config.app.reset or not time_for(1 if again else 3):
        if before.get("twice"):
            found.notes = [not_known_note(before.get("button", ""), _page_mask(ctx)), *found.notes]
        return {"double_press": {}}
    mask, notes = _page_mask(ctx), list[ReviewNote]()

    async def press(presses: TwoPresses, seen: Reopened, say: str) -> SentAgain | None:
        """What the form sent; None when the replay could not be done. It starts from the reset data, as every replay does."""
        ran = await _replay_alone(
            ctx, contract, picked.check, DOUBLE_PRESS_FOLDER, "A form that is saved with a double click", say,
            on_judged=seen.on_judged, before_step=seen.before_step, twice=presses,
        )
        return sent_again(presses.posts, picked.typed) if ran is not None and ran.passed and presses.told and not ran.stubbed else None

    async def press_once(say: str) -> Reopened | None:
        """What the page shows after one press; None when that did not save the form once."""
        seen = Reopened(picked.at)
        sent = await press(TwoPresses(picked.at, once=True), seen, say)
        return seen if sent is not None and sent.sent == sent.saved == 1 else None

    twice = TwoPresses(picked.at)
    shows: Shows = "unknown"
    double = Reopened(picked.at, lambda: not again and sent_again(twice.posts, picked.typed).pair is not None)
    try:
        sent = await press(twice, double, "Replaying a check with a double click on its last button")
        if sent is not None and sent.pair is not None and not again and time_for(2):
            single = await press_once("Replaying it with one click, to compare what the page shows")
            shows = compared(double, single) if single is not None else "unknown"
            if single is not None and shows in ("more", "other"):  # does the page say something else each time, whatever was saved?
                control = await press_once("Replaying it with one click again, as what the page shows differs") if time_for(1) else None
                if control is None or compared(single, control) != "same":
                    shows = "unknown"
    finally:
        if problem := await _data_put_back(ctx):
            did = "A program saved a form with a double click" if twice.posts else "A program replayed a check for a double click"
            notes.append(not_put_back_note(problem, mask, did))
    if sent is not None and sent.pair is not None:
        notes.append(twice_note(picked.button, sent.pair, picked.typed, mask, again=again, shows=shows))
    elif before.get("twice") and (sent is None or sent.sent != 1):
        notes.append(not_known_note(before.get("button", ""), mask))
    elif before.get("twice"):
        ctx.event("strategy", f'A double click on "{before.get("button", "")}" sends the form once now.')
    found.notes = [*notes, *found.notes]
    if sent is None or (sent.pair is None and sent.sent != 1):  # two that are not the same, or one that failed: nothing is known
        return {"double_press": {}}
    return {"double_press": {"check": picked.check_id, "button": shown_button(picked, mask), "twice": sent.pair is not None}}


async def _other_fields(ctx: RunContext, state: LoopState, contract: Contract, found: Any) -> dict[str, Any]:
    """Try the fields of the form that no check changes; what is lost is a note of the review, the rest a line (``tried_fields``)."""
    told = False

    async def run(check: Check, on_judged: Judged, before: BeforeStep) -> CheckResult | None:
        nonlocal told
        if ctx.elapsed() >= ctx.settings.wall_clock:
            return None
        say = "" if told else "Trying the fields of the form that no check changes"
        told = True
        return await _replay_alone(ctx, contract, check, OTHER_FIELDS_FOLDER, "The fields of the form that no check changes", say, on_judged, before)

    config = ctx.config()
    resets = config is not None and bool(config.app.reset)

    mask, not_put_back = _page_mask(ctx), list[ReviewNote]()

    async def put_back() -> None:
        if problem := await _data_put_back(ctx):
            not_put_back.append(not_put_back_note(problem, mask))

    tried = await try_other_fields(contract.goal, _with_checks(contract), replays(run), put_back=put_back if resets else None)
    lines = tried_lines(tried, mask)
    for line in [*(note.explanation for note in not_put_back), *lines]:
        ctx.event("strategy", line)
    said = [*not_put_back, lost_note(tried, contract.goal, mask), unsettled_note(state.get("lost_fields", []), tried, contract.goal, mask), cleared_note(tried, mask)]
    found.notes = [*(note for note in said if note is not None), *found.notes]
    return {"tried_fields": lines, "lost_fields": names_of([one.name for one in tried.lost], mask)}


async def _review_check(ctx: RunContext, state: LoopState, contract: Contract, found: Any) -> dict[str, Any]:
    """Put the review's one note that quotes the goal to the browser; what the state keeps of it (``review_check``).

    ``found`` is the review's result, changed in place: the note carries its check and what the browser saw,
    and the Checker's tokens are counted with the review's. The first review of a run that has such a note
    drafts the check (``crew/review_check.py: prove_in_browser``). The review after the one repair replays
    that same check and drafts none: refuted again, it stays a fact; passing, the note is answered. Off with
    ``[review] prove_notes``, like the Prover.
    """
    model = ctx.model_for("reviewer")
    if model is None or not (ctx.settings.prove_notes and prove_notes(ctx.project)):
        return {}

    async def replay(check: Check) -> CheckResult | None:
        say = "Replaying the check drafted from the review's note"
        return await _replay_alone(ctx, contract, check, REVIEW_CHECK_FOLDER, "Drafted from the review's note", say)

    kept = state.get("review_check")
    if kept is not None:
        earlier = ReviewNote.model_validate(kept)
        if earlier.check is None or earlier.check.status != "refuted":
            return {}  # one note in a run: drafted and settled already
        note = await replay_again(earlier, replay)
        # The Reviewer may have said the same of the repaired code: the check's answer is the one that is kept.
        found.notes = [n for n in found.notes if not (n.source == "reviewer" and n.goal_says == note.goal_says and n.proof is None)]
        found.notes = [*found.notes, note]
    else:
        approved = [(c.id, c.description, c.check) for c in contract.criteria if c.check is not None]
        note, ran = await prove_in_browser(
            found.notes, model, replay, goal=quoted_goal(contract.goal, contract.origin), approved=approved, project_dir=ctx.project,
            run_dir=ctx.run.path, budget=ctx.budget, secrets=ctx.secrets(), max_steps=_steps(ctx, "checker", DEFAULT_CHECKER_STEPS),
        )  # fmt: skip
        if ran is not None:
            found.steps, found.tokens_in, found.tokens_out = found.steps + ran.steps, found.tokens_in + ran.tokens_in, found.tokens_out + ran.tokens_out
            found.tokens_cached += ran.tokens_cached
            if ran.cost_usd is not None:
                found.cost_usd = (found.cost_usd or 0.0) + ran.cost_usd
        if note is None:
            return {}
    assert note.check is not None
    write_whole(ctx.run.path / REVIEW_CHECK_FILE, json.dumps(record(note), indent=2, ensure_ascii=False))
    ctx.event("strategy", f"The check drafted from the review's note {note.check.summary()}.")
    return {"review_check": note.model_dump(mode="json")}


async def _before_the_turn(ctx: RunContext, state: LoopState, contract: Contract, drafted: dict[str, Any] | None) -> str:
    """What the refuted check of the review after the turn says of the code before it: ``passed`` | ``refuted`` | ``not_run``.

    '' when that review has no refuted check. ``drafted``: its note, as the state keeps it. A browser saw a sentence of the goal
    not hold, and that ends the run for a person. Where the same check passes on the code from before the turn, the turn broke
    it: the code it followed is the better one, and it passed. The files are left as they were found.
    """
    note = ReviewNote.model_validate(drafted) if drafted else None
    if note is None or note.check is None or note.check.status != "refuted" or state.get("review_check"):
        return ""
    if ctx.elapsed() >= ctx.settings.wall_clock:
        return "not_run"
    _go_back(ctx, state["snapshots"][str(state.get("review_passed"))])
    check = Check.model_validate(note.check.check)
    say = "Replaying the same check on the code from before the repair"
    result = await _replay_alone(ctx, contract, check, f"{REVIEW_CHECK_FOLDER}-before", "Drafted from the review's note, on the code before the repair", say)
    _go_back(ctx, state["snapshots"][str(state["n"])])
    return verdict(result)[0]


def _crew(ctx: RunContext, agent: str) -> dict[str, Any]:
    """Who works in a step of Contexer's own, for an event: the agent by its name, and the model it reads with.

    Every event of a run says who acts (issue 233): ``contexer`` (its own agents, which only read), ``coder``
    (the coding agent, the only one that edits the project) or ``chromium`` (the browser that replays the checks).
    """
    model = ctx.model_for(agent)
    inner = getattr(model, "bound", model)
    name = getattr(inner, "model_name", None) or getattr(inner, "model", None)
    return {"actor": "contexer", "agent": agent, **({"model": name} if isinstance(name, str) and name else {})}


def _replay_watcher(ctx: RunContext) -> Callable[[str, ReplayProgress], None]:
    """What a replay reports while it runs, as events: the browser it launched, and each check as it starts and ends.

    The verdict still comes from the result of the replay; these events only show it happening (issue 234).
    """

    def tell(contract_id: str, progress: ReplayProgress) -> None:
        if progress.kind == "browser":
            ctx.detail(
                "browser",
                actor="chromium",
                contract=contract_id,
                browser=progress.browser,
                version=progress.version,
                headless=progress.headless,
                url=progress.url,
                checks=progress.total,
            )
            return
        said: dict[str, Any] = {"actor": "chromium", "contract": contract_id, "id": progress.criterion_id, "index": progress.index, "of": progress.total}
        if progress.kind == "check-done":
            said.update(passed=bool(progress.passed), verdict=progress.verdict, seconds=round(progress.seconds, 2), flaky=progress.flaky)
        ctx.detail(progress.kind, **said)

    return tell


def _announce_checks(ctx: RunContext) -> None:
    """Tell a view which checks decide this run, once for each version of the contract."""
    contract = ctx.contract
    if contract is None or ctx.announced == contract.content_hash():
        return
    ctx.announced = contract.content_hash()
    ctx.detail(
        "checks",
        contract_id=contract.id,
        goal=contract.goal,
        checks=[{"id": c.id, "description": c.description, "executable": c.check is not None} for c in contract.criteria],
        earlier_checks=check_count([*ctx.others, *ctx.unbuilt]),
    )



_SHOWN_NOTE_CHARS = 160


def _repair_turns(ctx: RunContext, state: LoopState) -> list[RepairTurn]:
    """Each repair turn whose files were kept, with the failure it was sent for and its own diff."""
    attempts, snapshots = _attempts(state), state.get("snapshots", {})
    turns: list[RepairTurn] = []
    stood: int | None = None
    for before, after in zip(attempts, attempts[1:], strict=False):
        # After a revert the turn began with an earlier attempt's files, and was shown that attempt's failures. After a
        # turn that was stopped before it changed a file (#324) it was sent what that one was: no check ran in between.
        if before.changed_files or ctx.result(before.n) is not None:
            stood = before.reverted_to if before.reverted_to is not None else before.n
        shown = ctx.result(stood)
        if after.reverted_to is not None or shown is None or str(stood) not in snapshots:
            continue
        failure = masked_for_agent(failure_report(shown), ctx.secrets())
        # All of the diff, as the review's scans get it: ``taken_out`` reads it by code and masks what it says.
        turns.append(RepairTurn(after.n, failure, ctx.shadow.diff(snapshots[str(stood)], after.snapshot, max_chars=None)))
    return turns


def _source(ctx: RunContext, commit: str) -> Iterator[str]:
    """The text of each file of the app that passed: no test, and nothing of Contexer's own."""
    return (text for path, text in ctx.shadow.texts(commit) if not is_test_path(path) and not path.startswith(".contexer/"))


def _held_readings(existing: Contract | None) -> dict[Narrowed, Narrowed]:
    """The readings of the goal a redraft is told of -> each as the contract holds it.

    One that a person approved with the checks is settled like one they chose, and is told as that. One that only a
    draft closed is told as that while it is open, so that the next draft does not lose it; at an approval a person
    read it, and it is told no more.
    """
    if existing is None:
        return {}
    approved, still_open = settled_readings(existing), open_readings(existing)
    kept = [r for r in existing.narrowed if r in approved or r in still_open]
    return {r.model_copy(update={"chosen": True}) if r in approved else r: r for r in kept}


def _first_sentence(text: str) -> str:
    """The first sentence of a note, on one line and at most ``_SHOWN_NOTE_CHARS`` long, for a line on the screen."""
    flat = " ".join(text.split())
    first = flat.split(". ", 1)[0].rstrip(".")
    return first if len(first) <= _SHOWN_NOTE_CHARS else f"{first[: _SHOWN_NOTE_CHARS - 1]}…"


def _cost(ctx: RunContext, used: Any) -> float | None:
    """What an agent's calls cost: the provider's figure or the budget's price for its model (``run_agent`` adds both up), else unknown."""
    if ctx.budget is None:
        return used.cost_usd
    return ctx.budget.cost_of(used.tokens_in, used.tokens_out, used.cost_usd)


def _steps(ctx: RunContext, agent: str, default: int) -> int:
    """The step cap the project set for an agent, or the agent's own."""
    return ctx.settings.agent_steps.get(agent) or default


def _budget_left(ctx: RunContext, agent_budget: float | None, spent: float) -> float | None:
    """What the coding agent may still spend: the smaller of its own budget and the run's."""
    left = None if agent_budget is None else agent_budget - spent
    total = ctx.budget.total_left() if ctx.budget is not None else None
    if total is None:
        return left
    return total if left is None else min(left, total)



def _situation(ctx: RunContext, state: LoopState) -> Situation:
    n = state["n"]
    repeats = state.get("repeats", {})
    views = [
        AttemptView(
            n=a.n,
            outcome=a.outcome,
            score=a.score,
            verified=a.verified,
            refuted=a.refuted,
            unverified=a.unverified,
            failing=sorted({sig_label(s) for s in a.signatures}),
            repeated=repeats.get(str(a.n), []),
            reverted_to=a.reverted_to,
        )
        for a in checked(_attempts(state))
    ]
    budget = ctx.settings.budget_usd
    result = ctx.result(n)
    findings = (state.get("app_error") or "") or (failure_report(result) if result is not None else "")
    snapshots = state.get("snapshots", {})
    before, now = snapshots.get("0"), state.get("current")
    return Situation(
        goal_contract=ctx.contract.id if ctx.contract is not None else "",
        baseline_ran=(state.get("baseline") or {}).get("ran"),
        regressions=sorted(result.decision.regressions) if result is not None else [],
        not_judged=list(result.decision.not_judged) if result is not None else [],
        changed_files=ctx.shadow.changed_paths(before, now) if before and now else [],
        attempts=views,
        rounds_left=ctx.settings.max_repair_rounds - (n - hung_turns(_attempts(state)) - 1),
        budget_left_usd=_budget_left(ctx, budget, state.get("cost_usd", 0.0)),
        best_attempt=state.get("best"),
        has_session=bool(state.get("session_id")),
        session=session_cost(state, time.time()),
        can_ask=ctx.can_ask,
        asked=state.get("asked", 0),
        findings=findings,
    )



def _said_of_replays(replayed: dict[str, Any], state: LoopState) -> str:
    """What the attempt's own replays came to, for the repair prompt; '' after a revert, as they are not about those files."""
    return str(replayed.get("said") or "") if replayed.get("n") == state["n"] and state.get("reverted_from") is None else ""


def _switch_models(ctx: RunContext, state: LoopState, situation: Situation) -> TriageDecision | None:
    """The decision to give the next turn to the second coding model, or None when that is not due.

    Code decides it and no model is asked: a Triage model that saw the same repairs fail would end the run
    one turn before the model that was set aside for exactly this. The switch is a fresh approach (a new
    session on the files as keep-best left them), so it is taken only where that move is allowed: with a
    round and money left.
    """
    stronger = ctx.escalation
    if stronger is None or not escalation_due(state, ctx.settings.escalate_after):
        return None
    if "fresh_approach" not in legal_moves(situation):
        return None
    repairs = state.get("stalled", 0)
    reason = (
        f"Switching the coding agent to {stronger.model or stronger.describe()} after {repairs} "
        f"repair{'' if repairs == 1 else 's'} that did not help; the next turn starts a new session."
    )
    return TriageDecision(move="fresh_approach", reason=reason, attempt=state["n"])


def _gate(ctx: RunContext, state: LoopState, n: int | None) -> GateDecision | None:
    """The gate's decision on attempt ``n``, computed again from the verdicts that were recorded.

    What is left out is read from the state, not from the result (``replays.py: _decided``): the checks that were
    failing before the first turn, every earlier check when that replay did not run, and the ones that fail on the code
    as it was found too.
    """
    result = ctx.result(n)
    if result is None:
        return None
    # [gate] flaky = "fail" is asked here, once: no turn can repair a pass
    again = _decided(ctx, state, result, n, flaky=ctx.settings.flaky_policy)
    return again if result.decision.outcome == "pass" else result.decision


def _commands_before(ctx: RunContext, state: LoopState) -> list[dict[str, Any]]:
    """The project's own commands as they end on the project as it was found, as the state keeps them (#281).

    The review runs the same commands after a pass. Without this, one that was failing all along (a lint whose
    linter is not installed) reads as the change's fault and costs a coding turn. Nothing is run when the
    review is off. A command may write files (a formatter): the project is put back as it was found.
    """
    if not ctx.settings.review:
        return []
    said = False

    def on_command(command: ProjectCommand, ran: CommandRun | None) -> None:
        nonlocal said
        if not said:
            said = True
            ctx.event("phase-quiet", "Running the project's own commands on the project as it is, before the first turn", actor="contexer")
        ctx.command_event(command, ran)

    runs = commands_before(ctx.project, ctx.settings.command_timeout, on_command)
    found = state["snapshots"]["0"]
    if said and ctx.shadow.changed_paths(found, ctx.shadow.snapshot()):
        ctx.shadow.restore(found)
    failing = failing_before_line(runs, ctx.project)
    if failing:
        ctx.event("strategy", failing)
    return [ran.model_dump(mode="json", exclude=set() if ran.status == "not_run" else {"output_tail"}) for ran in runs]


def _restart_if_dependencies_changed(ctx: RunContext, a: str, b: str) -> None:
    app = ctx.app
    if app is not None and app.server is None:
        return
    if DEPENDENCY_FILES & {Path(p).name for p in ctx.shadow.changed_paths(a, b)}:
        if app is None:
            ctx.needs_install = True  # by the next start
            return
        app.needs_install = True
        try:
            _restart_on_changed_files(ctx, app)
        except _NOT_STARTED as exc:  # the next attempt restarts it and reports the failure
            ctx.event("app", f"The app did not restart after the revert: {exc}")
