"""Whether a value the goal's own check expects, in a row none of its steps touches, was ever on the page (#404).

Seen live: a check edits one loan and expects ``Rate 0%`` of the other, which has always said 6%. The app was right and the
check failed, so it was repaired for it, and the repair broke something else.

A replay keeps what the page says in the place of such a value (``contract/untouched.py``, ``CheckResult.page_says``).
That alone is no reason to doubt the check: the change may have broken that row, and that is repaired. So it is compared
with what the page said before the first turn:

* the page the checks were drafted from, when they were drafted in this run (``drafted_seen``);
* else the pages those checks open, read once before the first turn (``page_before``). They are only read: no step of a
  check is taken on them.

The code as it was found is not asked for it afterwards, as it is for an earlier check (``found_code.py``): a change that
spoiled the row in a database spoiled it for that code too, and the page would "always have said so".

The check is doubted (``crew/checkfacts.py: never_said``) when all that failed in it is such a value, the page says there
what it said before, and the check itself says that the other rows stay as they are (``untouched.py: holds_still``). Then no
coding turn is spent on it, and a person corrects the check or says that the app has to change that row. Nothing is passed,
failed or dropped here. Where nothing was read, or the page did have the expected value, it is repaired as before.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from contexer.addresses import credential_values
from contexer.contract.samename import items_there_several_times
from contexer.contract.stays import rest_stays
from contexer.contract.untouched import expected_value, goal_gives, holds_still, values_in
from contexer.gate.models import RunResult
from contexer.gate.session import DEV_SERVER_LOAD_TIMEOUT, VerificationSession
from contexer.graph.context import RunContext
from contexer.graph.facts import _contract
from contexer.graph.replays import _verdicts
from contexer.graph.state import LoopState
from contexer.observer.network import site
from contexer.pagefacts import fact_lines, rows_in
from contexer.verification.checks import Check, mask_here, masking
from contexer.verification.models import AcceptanceCriterion
from contexer.verification.runner import app_address

# How many pages are read before the first turn, and how much of their rows is kept.
_MAX_PAGES = 3
_MAX_CHARS = 40_000


async def read_before_the_change(ctx: RunContext, state: LoopState, start: Callable[[], str | None]) -> dict[str, Any]:
    """In the ``baseline`` node: the rows of the pages the checks of an approved contract open. ``start`` starts the app.

    Only for a check that says the other rows stay and expects a value of one. Nothing is read once a turn has run.
    """
    turned = any(n != "0" for n in state.get("snapshots") or {})
    if turned or state.get("page_before") is not None or rows_in(state.get("drafted_seen") or ""):
        return {}
    contract = _contract(ctx)
    checks = [c.check for c in contract.criteria if c.check is not None and rest_stays(c.description) and _of_a_value(c.check)]
    if not checks or start() is not None or ctx.app is None:
        return {}
    session = VerificationSession(ctx.project, ctx.run, config=ctx.config())
    if await session.put_data_back(ctx.app) is not None:
        return {"page_before": ""}  # what an earlier run left there is not what the page has always said
    kept: list[str] = []
    try:
        signed_in = await session.signed_in_state(ctx.app)
        extra: dict[str, Any] = {"storage_state": signed_in} if signed_in is not None else {}
        if ctx.app.kind == "dev":
            extra["timeout"] = DEV_SERVER_LOAD_TIMEOUT
        for path in list(dict.fromkeys(_opens(check) for check in checks))[:_MAX_PAGES]:
            try:
                address = app_address(ctx.app.url, path)
            except ValueError:
                continue  # not a page of the app: the replay does not open it either
            with masking(session.verifier.runner.secrets), masking(credential_values(ctx.app.url)):
                page = (await session.observer.observe(address, screenshot=False, patient=True, **extra)).masked(mask_here())
            if page.success and site(page.landed_url or address) == site(ctx.app.url):
                kept += fact_lines(page.rows, [], contract.goal, _MAX_CHARS)
    except Exception as exc:  # noqa: BLE001 - what cannot be read is not known, and the check is repaired as before
        ctx.event("strategy", f"What the page says before this change could not be read ({type(exc).__name__}).")
    return {"page_before": "\n".join(kept)}


def _of_a_value(check: Check) -> bool:
    """Whether ``check`` expects a value this can be asked of, on the data and as the user every check starts with."""
    return not check.data and not check.login and any(expected_value(expectation) for expectation in check.expect)


def _opens(check: Check) -> str:
    """The page ``check`` is on when it does something: the last address it opens before that. '' is where the app starts."""
    path = ""
    for step in check.steps:
        if step.action == "goto":
            path = step.value or ""
        elif step.action != "wait":
            break
    return path


def doubt_what_it_always_said(ctx: RunContext, state: LoopState, result: RunResult) -> None:
    """In the ``score`` node, before the failures of ``result`` are read: marks the check results the page has always
    said that way."""
    before = rows_in(state.get("drafted_seen") or "") or rows_in(state.get("page_before") or "")
    contract, found, marked = _contract(ctx), _verdicts(result), False
    for criterion in contract.criteria if before else ():
        label = f"{contract.id}/{criterion.id}"
        if label not in found or found[label].verdict == "verified" or criterion.check is None:
            continue
        seen = found[label].check_result
        if seen is None or seen.limited or seen.failed_step or not seen.page_says:
            continue
        failed = {outcome.description for outcome in seen.outcomes if not outcome.passed}
        said = values_in(criterion.check, before, contract.goal)
        if failed and all(at in said and said[at].shown == seen.page_says.get(at) for at in failed) and _all_stay(criterion, failed, said, contract.goal):
            seen.page_said_as_found = marked = True
            ctx.event("strategy", f"{label} expects a value in a row that no step of it touches, and the page said another one there before this change too.")
    if marked:
        ctx.save_result(state["n"], result)


def doubt_what_was_there_several_times(ctx: RunContext, state: LoopState, result: RunResult) -> None:
    """In the ``score`` node too: marks the results of checks that failed for nothing but that what they act in is several elements,
    when the page they were drafted from had it several times already (#604). Where the change drew it twice nothing is marked."""
    contract, found, marked = _contract(ctx), _verdicts(result), False
    for criterion in contract.criteria:
        label = f"{contract.id}/{criterion.id}"
        seen = found[label].check_result if label in found else None
        if criterion.check is None or seen is None or seen.passed or seen.limited or not seen.several or seen.page_errors:
            continue
        there = items_there_several_times(criterion.check, state.get("drafted_seen"), contract.goal)
        failed = [seen.failed_step] if seen.failed_step else [outcome.actual for outcome in seen.outcomes if not outcome.passed]
        stopped = [next((item for item in there if f"{item} matched " in said), "") for said in failed]
        if stopped and all(stopped):
            item = stopped[0]
            seen.several_as_found = marked = True
            ctx.event("strategy", f"{label} acts in {item}. The page had {there[item]} of that name before this change, so no coding turn is spent on it.")
    if marked:
        ctx.save_result(state["n"], result)


def _all_stay(criterion: AcceptanceCriterion, failed: set[str], said: dict[str, Any], goal: str) -> bool:
    """Whether the check says that each of those rows stays as it is, and the goal gives none of the values."""
    assert criterion.check is not None
    given = {e.describe() for e in criterion.check.expect if e.describe() in failed and goal_gives(goal, e, said[e.describe()].shown)}
    return not given and all(holds_still(said[at], criterion.description, goal) for at in failed)
