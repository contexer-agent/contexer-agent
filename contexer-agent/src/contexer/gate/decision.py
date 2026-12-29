"""Turning verdicts into a gate outcome.

The rules are deliberately fail-safe:

* only checks executed in a browser (``proven``) can pass or fail the gate;
* anything that could not be decided blocks as ``needs_action``, never as a
  quiet pass;
* a contract that is a draft, or was edited after approval, is not trusted
  until a person approves it;
* a goal compiled into checks that do not test it (no model drafted them, or
  nothing in the app shows what it asks) is not proven by the page loading
  (``goal_not_proven``);
* LLM-judged criteria are advisory unless the policy says ``block``, because a
  noisy judge in a merge gate gets switched off;
* under ``block`` a criterion with no check that no model judged is undecided,
  so it blocks as ``needs_action``. No command gives the verifier a model today,
  so that is every criterion with no check: before, ``block`` changed nothing,
  and a criterion whose check was lost to a misspelt key passed as advice;
* a check named in ``stale`` that fails is left out and listed. Only a run
  passes ``stale``: it replayed the earlier contracts before its first turn,
  so it knows which of their checks this change did not break. ``contexer
  verify``, ``contexer replay``, the MCP server and the stop hook have no such
  replay, and a failing approved check fails there;
* a check named in ``unjudged`` that fails is left out too, and listed as not
  judged. A run passes it every earlier check when that replay before its first
  turn did not run (#304): nothing says whether the check passed before, so it is
  neither charged to the change nor proven. One that passes ran, and counts;
* so is a check named in ``as_found`` that fails: a run replayed it on the code as it was found, on the data as
  it is now, and it failed there in the same way (#370). Not judged either, with a reason of its own. The outcome is
  the attempt's, which such a check does not take away; the run that ends on it ends for a person
  (``graph/nodes.py: finalize``);
* a check that failed once and then passed on the same code (flaky) counts as
  verified and changes no outcome or exit code, but it is listed and given a
  caveat (never a reason: what reads the reasons takes them for what to fix): a
  pass with no word of it was a green status for a check that had failed on
  that commit (#216);
* a check that failed while the app answered 429 to the replay's own requests is unverified, with what the
  app limited as its reason: ``needs_action``, never a failure of the code and never a pass (#283). One that
  passed when replayed alone after the wait the app asked for is verified, not flaky, with a caveat;
* that is ``flaky="pass"``. Under ``flaky="fail"`` a flaky check is counted as
  refuted and fails the gate, with a reason that names it. ``flaky_policy`` says
  which one holds: what ``[gate] flaky`` in contexer.toml says, and when it says
  nothing, "fail" for the merge gate in CI and "pass" everywhere else. A merge
  is where "it passed the second time" is paid for by everyone after.
"""

from __future__ import annotations

import os
from collections.abc import Collection, Mapping

from contexer.gate.models import AsFound, ContractOutcome, FlakyPolicy, GateDecision, GateOutcome, JudgedPolicy
from contexer.verification.checks import PUT_IT_BACK
from contexer.verification.shown_name import renamed_lines

_SEVERITY: dict[GateOutcome, int] = {"pass": 0, "needs_action": 1, "fail": 2, "error": 3}


def decide(
    outcomes: list[ContractOutcome],
    *,
    require_approval: bool = True,
    judged_policy: JudgedPolicy = "advisory",
    app_error: str | None = None,
    stale: Collection[str] = (),
    flaky: FlakyPolicy = "pass",
    unjudged: Collection[str] = (),
    unjudged_why: str = "",
    as_found: Mapping[str, AsFound] | None = None,
    as_found_why: str = "",
    stale_since: Mapping[str, str] | None = None,
) -> GateDecision:
    if app_error:
        return GateDecision(outcome="error", reasons=[app_error])
    if not outcomes:
        return GateDecision(outcome="needs_action", reasons=["No contracts to verify."])

    worst: GateOutcome = "pass"
    reasons: list[str] = []
    counts = {"verified": 0, "refuted": 0, "unverified": 0, "advisory": 0}
    left_out: list[str] = []
    not_judged: list[str] = []
    fails_as_found: dict[str, AsFound] = {}
    flaky_checks: list[str] = []
    stubbed: list[str] = []
    not_put_back: list[str] = []  # failed, and passed on data that was left (#366)
    caveats: list[str] = []

    def escalate(level: GateOutcome, reason: str) -> None:
        nonlocal worst
        reasons.append(reason)
        if _SEVERITY[level] > _SEVERITY[worst]:
            worst = level

    for outcome in outcomes:
        cid = outcome.contract.id
        if outcome.error:
            escalate("error", f"[{cid}] {outcome.error}")
            continue
        if require_approval and outcome.status == "draft":
            # A draft nobody wants (a goal that was tried once) kept every later gate at "needs action".
            escalate(
                "needs_action",
                f"[{cid}] is a draft; approve it with `contexer contract approve {cid}`, or remove it with "
                f"`contexer contract remove {cid}`.",
            )
        elif require_approval and outcome.status == "modified":
            escalate("needs_action", f"[{cid}] changed after it was approved; review and re-approve it.")

        verification = outcome.verification
        if verification is None:
            escalate("error", f"[{cid}] was not verified.")
            continue
        if not verification.criteria_results:
            escalate("error", f"[{cid}] {verification.reason or 'produced no verdicts'}")
            continue

        gating = 0
        for result in verification.criteria_results:
            counts_toward_gate = result.proven or (judged_policy == "block" and result.method == "judgment")
            if judged_policy == "block" and not counts_toward_gate:
                # No check ran and no model judged it: what is left is a match of keywords, which decides nothing.
                gating += 1
                counts["unverified"] += 1
                escalate(
                    "needs_action",
                    f"[{cid}/{result.criterion_id}] has no check, and nothing judged it: with judged set to \"block\" a "
                    "criterion with no check does not pass. Give it a check, or set judged to \"advisory\".",
                )
                continue
            if not counts_toward_gate:
                counts["advisory"] += 1
                continue
            gating += 1
            verdict = result.verdict
            if verdict != "verified" and f"{cid}/{result.criterion_id}" in stale:
                left_out.append(f"{cid}/{result.criterion_id}")
                continue
            if verdict != "verified" and f"{cid}/{result.criterion_id}" in unjudged:
                not_judged.append(f"{cid}/{result.criterion_id}")
                continue
            if verdict != "verified" and (seen := (as_found or {}).get(f"{cid}/{result.criterion_id}")) is not None:
                not_judged.append(f"{cid}/{result.criterion_id}")
                fails_as_found[f"{cid}/{result.criterion_id}"] = seen
                continue
            check = result.check_result
            if verdict == "verified" and check is not None and check.flaky and flaky == "fail":
                # It passed, on its second replay. Here that is not a pass: it is why, so it is a reason.
                counts["refuted"] += 1
                flaky_checks.append(f"{cid}/{result.criterion_id}")
                escalate(
                    "fail",
                    f"[{cid}/{result.criterion_id}] {result.description}: flaky, which does not pass here. {check.flaky_line()} "
                    'To let a flaky check pass the gate, set [gate] flaky = "pass" in contexer.toml.',
                )
                continue
            counts[verdict] += 1
            if verdict == "verified" and check is not None and check.flaky:
                flaky_checks.append(f"{cid}/{result.criterion_id}")
                caveats.append(
                    f"[{cid}/{result.criterion_id}] {result.description}: counts as passed, but it is flaky. {check.flaky_line()}"
                )
            if verdict == "verified" and check is not None and check.limit_line():
                # It ran and passed once the app's rate limit let it: a pass, and a word about the limit (#283).
                caveats.append(f"[{cid}/{result.criterion_id}] {result.description}: passed. {check.limit_line()}")
            if verdict == "verified" and check is not None and check.stubbed:
                # A pass, and weaker proof than one on the live service: said beside it, never as a reason.
                stubbed.append(f"{cid}/{result.criterion_id}")
                caveats.append(f"[{cid}/{result.criterion_id}] {result.description}: passed with stubbed responses. {check.stubbed_line()}")
            if verdict != "verified" and check is not None and check.passed_on_left_data:
                not_put_back.append(f"{cid}/{result.criterion_id}")
            if verdict == "refuted":
                escalate("fail", f"[{cid}/{result.criterion_id}] {result.description}: {result.evidence}")
            elif verdict == "unverified":
                escalate(
                    "needs_action",
                    f"[{cid}/{result.criterion_id}] could not be checked: {result.evidence}",
                )
        if gating == 0:
            escalate("needs_action", f"[{cid}] has no executable checks, so nothing was proven.")
        elif outcome.status != "draft" and (fits := outcome.contract.why_it_fits_every_goal(judged_policy)):
            # Approved by a version that still did. Its gate stays green with an update, and says what that is worth (#538).
            caveats.insert(0, f"[{cid}] A pass of it says nothing about its goal: {fits}. Add a check for the goal, and approve it again.")
        elif outcome.contract.only_finds_quoted_words():
            caveats.insert(0, f"[{cid}] {outcome.contract.what_little_it_shows()}")

    if not_put_back:  # beside the reasons: a repair prompt reads those, and contexer.toml is not the coding agent's
        caveats.append(f"{', '.join(not_put_back)} failed, and passed on a later replay, on data that other checks may have changed. {PUT_IT_BACK}")
    caveats += renamed_controls(outcomes)
    return GateDecision(
        outcome=worst,
        reasons=reasons,
        caveats=caveats,
        verified=counts["verified"],
        refuted=counts["refuted"],
        unverified=counts["unverified"],
        advisory=counts["advisory"],
        stale=left_out,
        stale_since={label: run for label, run in (stale_since or {}).items() if run and label in left_out},
        not_judged=not_judged,
        not_judged_why=unjudged_why if len(not_judged) > len(fails_as_found) else "",
        fails_as_found=fails_as_found,
        fails_as_found_why=as_found_why if fails_as_found else "",
        flaky=flaky_checks,
        flaky_fails=flaky == "fail" and bool(flaky_checks),
        stubbed=stubbed,
    )


def running_in_ci(env: Mapping[str, str] | None = None) -> bool:
    """Whether this process is a CI job: GitHub Actions says so, and nearly every other CI sets ``CI``."""
    env = os.environ if env is None else env
    return env.get("GITHUB_ACTIONS") == "true" or env.get("CI", "").strip().lower() not in ("", "0", "false", "no")


def flaky_policy(setting: FlakyPolicy | None, *, in_ci: bool, run: bool = False) -> FlakyPolicy:
    """What a flaky check does to the gate: ``[gate] flaky`` when the project set it, else by where the gate runs.

    Unset, a flaky check passes in ``contexer run`` (``run=True``) and on a person's machine, as it always
    did, and does not pass the merge gate in CI (``verify`` and ``replay`` there).
    """
    if setting is not None:
        return setting
    return "fail" if in_ci and not run else "pass"


def goal_not_proven(decision: GateDecision, reason: str) -> GateDecision:
    """``decision`` for a goal that was just compiled into checks which do not test it: never a pass.

    ``contexer verify "<goal>"`` asks no approval, so a draft counts as it is. When no model drafted it
    the one check that gates is "the page loads without errors", which passes for any goal on any page
    that loads. Seen on 0.9.0: "PASS: 1 verified", exit 0, for a shopping cart on a page that says
    "Hello". ``reason`` says why nothing tests the goal and what to do; it comes first. What was seen
    stays counted, and an outcome that is already worse stays.
    """
    outcome = decision.outcome if _SEVERITY[decision.outcome] > _SEVERITY["needs_action"] else "needs_action"
    return decision.model_copy(update={"outcome": outcome, "reasons": [reason, *decision.reasons]})


def renamed_controls(outcomes: list[ContractOutcome]) -> list[str]:
    """A caveat for a control a goal names in quotes that a person sees under other words (#323). It changes no outcome."""
    return [
        line
        for outcome in outcomes
        for line in renamed_lines(
            outcome.contract.goal,
            [
                (f"{outcome.contract.id}/{r.criterion_id}", r.check_result)
                for r in (outcome.verification.criteria_results if outcome.verification else [])
                if r.check_result is not None
            ],
        )
    ]
