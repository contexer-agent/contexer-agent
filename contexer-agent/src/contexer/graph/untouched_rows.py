"""Whether a value the goal's own check expects, in a row none of its steps touches, was ever on the page (#404).

Seen live: a check edits one loan and expects ``Rate 0%`` of the other, which has always said 6%. The app was right and the
check failed, so it was repaired for it, and the repair broke something else.

A replay keeps what the page says in the place of such a value (``contract/untouched.py``, ``CheckResult.page_says``).
That alone is no reason to doubt the check: the change may have broken that row, and that is repaired. So it is compared
with what the page said before the change:

* the page the checks were drafted from, when they were drafted in this run (``drafted_seen``);
* else the code as it was found, asked once for a check in a run (``found_code.py``). Its first step may well fail there,
  because the feature is missing. What the page says in that row is read all the same.

Only when that is the same text, for everything that failed in the check, is it doubted (``crew/checkfacts.py:
never_said``): no coding turn is spent on it, and a person corrects the check or says that the app has to change that row.
Nothing is passed, failed or dropped here. When there is no answer the check is repaired as before.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from contexer.contract.untouched import goal_gives, values_in
from contexer.gate.models import RunResult
from contexer.graph.context import RunContext
from contexer.graph.facts import _contract
from contexer.graph.found_code import on_the_found_code, why_not
from contexer.graph.replays import _verdicts
from contexer.graph.state import LoopState
from contexer.pagefacts import rows_in
from contexer.verification.checks import CheckResult
from contexer.verification.models import AcceptanceCriterion


async def ask_what_the_page_said(ctx: RunContext, state: LoopState, result: RunResult, start: Callable[[], str | None]) -> dict[str, Any]:
    """In the ``score`` node, before the failures of ``result`` are read. What the state gets; empty: there was nothing to ask.

    ``start`` starts the app and answers why it did not: a run that was resumed in this node has none yet.
    """
    failing = _to_ask(ctx, result)
    if not failing:
        return {}
    said = dict(state.get("said_before") or {})
    contract, drafted = _contract(ctx), rows_in(state.get("drafted_seen") or "")
    for label, (criterion, seen) in failing.items():
        if label not in said and criterion.check is not None:
            read = {at: other.shown for at, other in values_in(criterion.check, drafted, contract.goal).items()}
            if _failed(seen) <= read.keys():
                said[label] = read
    left = {label: seen for label, (_criterion, seen) in failing.items() if label not in said}
    if left:
        said |= await _as_it_was_found(ctx, state, left, start)
    for label, (_criterion, seen) in failing.items():
        before = said.get(label) or {}
        if all(before.get(at) == seen.page_says[at] for at in _failed(seen)):
            seen.page_said_as_found = True
            ctx.event("strategy", f"{label} expects a value in a row that no step of it touches, and the page said another one there before this change too.")
    ctx.save_result(state["n"], result)
    return {"said_before": said}


def _to_ask(ctx: RunContext, result: RunResult) -> dict[str, tuple[AcceptanceCriterion, CheckResult]]:
    """The goal's own checks of which nothing failed but such values, and none that the goal gives."""
    contract, rows = _contract(ctx), _verdicts(result)
    found: dict[str, tuple[AcceptanceCriterion, CheckResult]] = {}
    for criterion in contract.criteria:
        label = f"{contract.id}/{criterion.id}"
        seen = rows[label].check_result if label in rows and rows[label].verdict != "verified" else None
        if criterion.check is None or seen is None or seen.limited or seen.failed_step or not seen.page_says:
            continue
        given = {e.describe() for e in criterion.check.expect if (at := e.describe()) in seen.page_says and goal_gives(contract.goal, e, seen.page_says[at])}
        if _failed(seen) and _failed(seen) <= seen.page_says.keys() - given:
            found[label] = (criterion, seen)
    return found


def _failed(seen: CheckResult) -> set[str]:
    return {outcome.description for outcome in seen.outcomes if not outcome.passed}


async def _as_it_was_found(
    ctx: RunContext, state: LoopState, failing: dict[str, CheckResult], start: Callable[[], str | None]
) -> dict[str, dict[str, str]]:
    """What the page of the code as it was found says there, for each of ``failing``. An empty one had no answer."""
    n, problem = state["n"], why_not(ctx, state)
    if not problem:
        found = state["snapshots"]["0"]
        changed = ctx.shadow.changed_paths(found, ctx.shadow.snapshot())
        if not changed:  # the attempt is that code
            return {label: dict(seen.page_says) for label, seen in failing.items()}
        if ctx.app is None and (why := start()) is not None:
            problem = f"the app did not start: {why.splitlines()[0]}"
        else:
            count = f"{len(failing)} check{'' if len(failing) == 1 else 's'} of the goal"
            why = f"expect{'s' if len(failing) == 1 else ''} a value in a row that no step touches"
            rows, problem, _went_back = await on_the_found_code(ctx, n, set(failing), found, state["snapshots"].get(str(n)), changed, count, why)
            if not problem:
                return {label: dict(r.check_result.page_says) if (r := rows.get(label)) and r.check_result else {} for label in failing}
    ctx.event("strategy", f"What the page said before this change could not be read ({problem}), so {', '.join(sorted(failing))} is repaired as any other.")
    return {label: {} for label in failing}
