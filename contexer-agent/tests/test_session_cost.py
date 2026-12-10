"""Whether a repair continues the coding agent's session or starts a fresh one (issue 241, step 5).

The rule is code with its numbers as named constants (``crew/session_cost.py``). It can only take the same
session away from the moves Triage may choose: a model never gets a move the rule refused.
"""

from __future__ import annotations

from typing import Any

import pytest
from langchain_core.messages import HumanMessage

from contexer.agents.base import AgentTurn, CallWatch, TokenCounts
from contexer.controller.models import Attempt
from contexer.crew.session_cost import (
    CACHE_LIFETIME_SECONDS,
    HISTORY_LARGE,
    HISTORY_OUTGROWN,
    HISTORY_WORTH_DROPPING,
    SessionCost,
    session_choice,
)
from contexer.crew.triage import AttemptView, Situation, legal_moves, rule_move, triage
from contexer.graph.facts import session_cost
from tests.fakes import ScriptedChatModel, submit

# One request of OpenCode 1.4.3 before any work, as measured on 2026-12-09; and the same with `--lean`.
FIXED = 26_000
LEAN_FIXED = 6_500
WARM = 60.0
COLD = CACHE_LIFETIME_SECONDS + 1


def _cost(history: int, idle: float | None = WARM, *, fixed: int = FIXED, cached: bool | None = True) -> SessionCost:
    return SessionCost(fixed=fixed, history=history, idle_seconds=idle, cached=cached)


# -- the rule, one test a branch ---------------------------------------------------------------------


def test_the_numbers_are_the_ones_the_cost_page_names() -> None:
    assert (CACHE_LIFETIME_SECONDS, HISTORY_OUTGROWN, HISTORY_LARGE, HISTORY_WORTH_DROPPING) == (300.0, 3.0, 1.0, 20_000)


def test_without_counts_the_rule_says_nothing() -> None:
    assert session_choice(None) is None


def test_a_small_history_on_a_warm_cache_continues_the_session() -> None:
    choice = session_choice(_cost(4_000))
    assert choice is not None and not choice.fresh
    assert "4.0k" in choice.reason and "26.0k" in choice.reason and "1m 00s" in choice.reason


def test_a_history_that_outgrew_the_fixed_cost_starts_fresh_even_on_a_warm_cache() -> None:
    at_the_mark = session_choice(_cost(int(HISTORY_OUTGROWN * FIXED)))
    past_it = session_choice(_cost(int(HISTORY_OUTGROWN * FIXED) + 1))
    assert at_the_mark is not None and not at_the_mark.fresh
    assert past_it is not None and past_it.fresh
    assert "78.0k" in past_it.reason and "26.0k" in past_it.reason and "fresh session" in past_it.reason


def test_a_cold_cache_and_a_large_history_start_fresh() -> None:
    choice = session_choice(_cost(30_000, COLD))
    assert choice is not None and choice.fresh
    assert "5m 01s" in choice.reason and "30.0k" in choice.reason


def test_a_cold_cache_alone_does_not_start_fresh() -> None:
    choice = session_choice(_cost(int(HISTORY_LARGE * FIXED), COLD))
    assert choice is not None and not choice.fresh


def test_a_large_history_alone_does_not_start_fresh() -> None:
    choice = session_choice(_cost(30_000, CACHE_LIFETIME_SECONDS))  # at the lifetime, not past it
    assert choice is not None and not choice.fresh


def test_a_route_with_no_cache_is_cold_however_short_the_wait() -> None:
    choice = session_choice(_cost(30_000, 5.0, cached=False))
    assert choice is not None and choice.fresh and "read nothing from a cache" in choice.reason


def test_a_wait_nobody_measured_is_not_taken_for_a_cold_cache() -> None:
    choice = session_choice(_cost(30_000, None, cached=None))
    assert choice is not None and not choice.fresh


def test_a_history_too_small_to_be_worth_dropping_continues_whatever_the_ratio() -> None:
    """With a lean agent the fixed cost is small: three times it is less than the files a fresh session reads again."""
    under = session_choice(_cost(HISTORY_WORTH_DROPPING, COLD, fixed=LEAN_FIXED, cached=False))
    over = session_choice(_cost(HISTORY_WORTH_DROPPING + 1, COLD, fixed=LEAN_FIXED))
    assert HISTORY_WORTH_DROPPING > HISTORY_OUTGROWN * LEAN_FIXED
    assert under is not None and not under.fresh
    assert over is not None and over.fresh


# -- the rule narrows what Triage may choose ---------------------------------------------------------


def _situation(session: SessionCost | None, **fields: Any) -> Situation:
    base: dict[str, Any] = {
        "attempts": [AttemptView(n=1, outcome="fail", score=3, verified=3, refuted=1, failing=["todo/count"])],
        "rounds_left": 2,
        "best_attempt": 1,
        "session": session,
    }
    return Situation(**{**base, **fields})


def test_the_same_session_is_no_legal_move_once_the_rule_says_fresh() -> None:
    assert legal_moves(_situation(_cost(100_000))) == ["fresh_approach", "stop"]
    assert legal_moves(_situation(_cost(4_000))) == ["repair_same_session", "fresh_approach", "stop"]
    assert legal_moves(_situation(None)) == ["repair_same_session", "fresh_approach", "stop"]  # no counts: as before


def test_the_rules_start_fresh_with_the_rules_own_reason() -> None:
    decision = rule_move(_situation(_cost(100_000)))
    choice = session_choice(_cost(100_000))
    assert choice is not None
    assert (decision.move, decision.reason, decision.source) == ("fresh_approach", choice.reason, "rules")
    assert rule_move(_situation(_cost(4_000))).move == "repair_same_session"


def test_a_failure_that_came_back_keeps_its_own_reason() -> None:
    again = AttemptView(n=2, outcome="fail", score=3, failing=["todo/count"], repeated=["todo/count"])
    decision = rule_move(_situation(_cost(100_000), attempts=[AttemptView(n=1, outcome="fail", score=3), again]))
    assert decision.move == "fresh_approach" and "Same failure again" in decision.reason


@pytest.mark.anyio
async def test_a_model_cannot_choose_the_session_the_rule_took_away() -> None:
    # It insists at every step: each time it is told the move is not allowed now (#247), the corrections run
    # out, and the rules start fresh.
    model = ScriptedChatModel(*[submit(move="repair_same_session", reason="It remembers what it tried.")] * 10)
    decision = await triage(_situation(_cost(100_000)), model)
    assert decision.move == "fresh_approach" and decision.source == "rules"
    assert "repair_same_session" in decision.rejected
    assert "'repair_same_session', which is not allowed now" in str(model.seen[1][-1].content)
    task = next(m for m in model.seen[0] if isinstance(m, HumanMessage)).text
    assert "`repair_same_session`" not in task  # the move is not offered ...
    assert "100.0k" in task  # ... and the task says why


@pytest.mark.anyio
async def test_a_model_may_still_start_fresh_where_the_rule_would_continue() -> None:
    model = ScriptedChatModel(submit(move="fresh_approach", reason="The idea is a dead end."))
    decision = await triage(_situation(_cost(4_000)), model)
    assert (decision.move, decision.source) == ("fresh_approach", "model")


# -- the first and the latest model call of a turn ---------------------------------------------------


def _so_far(input: int, read: int, output: int, calls: int | None) -> TokenCounts:
    return TokenCounts(input=input, cache_read=read, output=output, calls=calls)


def test_the_first_call_is_kept_and_the_latest_is_what_the_last_report_added() -> None:
    watch = CallWatch()
    watch.see(_so_far(26_000, 0, 100, 1))
    watch.see(_so_far(27_000, 26_000, 300, 2))
    watch.see(_so_far(27_500, 53_500, 400, 3))
    assert watch.first == _so_far(26_000, 0, 100, 1)
    assert watch.last == _so_far(500, 27_500, 100, 1)


def test_a_first_message_that_arrives_in_pieces_is_one_call() -> None:
    """Claude Code sends a message once per block, the same message id and a count that can grow."""
    watch = CallWatch()
    watch.see(_so_far(900, 400, 10, 1))
    watch.see(_so_far(900, 400, 80, 1))
    assert watch.first == _so_far(900, 400, 80, 1) and watch.last == watch.first


def test_calls_that_were_reported_together_cannot_be_told_apart() -> None:
    watch = CallWatch()
    watch.see(_so_far(2_000, 400, 200, 2))
    assert watch.first is None and watch.last is None
    watch.see(_so_far(2_500, 2_400, 300, 3))
    assert watch.first is None and watch.last == _so_far(500, 2_000, 100, 1)


def test_an_agent_that_does_not_count_its_calls_has_no_first_call() -> None:
    watch = CallWatch()
    watch.see(None)
    watch.see(_so_far(5_000, 3_000, 200, None))  # Codex: one count for the turn, no calls
    assert watch.first is None and watch.last is None


def test_a_count_that_starts_again_is_a_new_turn() -> None:
    """A cut-off turn whose session could not be continued is run again: the second run's first call is the turn's."""
    watch = CallWatch()
    watch.see(_so_far(1_000, 0, 10, 1))
    watch.see(_so_far(2_000, 1_000, 20, 2))
    watch.see(_so_far(700, 0, 5, 1))
    assert watch.first == _so_far(700, 0, 5, 1) and watch.last == watch.first


# -- the state as the rule reads it ------------------------------------------------------------------


def _attempt(n: int, *, fresh: bool, first: TokenCounts | None, last: TokenCounts | None, usage: TokenCounts | None = None) -> dict[str, Any]:
    turn = AgentTurn(status="completed", session_id="ses_1", usage=usage, first_call=first, last_call=last)
    attempt = Attempt(n=n, kind="implement" if n == 1 else "repair", fresh_session=fresh, agent=turn, snapshot="s", outcome="fail", score=1)
    return attempt.model_dump(mode="json")


def test_the_fixed_cost_is_the_sessions_first_request_and_the_history_what_its_last_call_carried_beyond_it() -> None:
    first = _attempt(1, fresh=True, first=_so_far(26_000, 0, 100, 1), last=_so_far(1_000, 29_000, 200, 1))
    used = _so_far(4_000, 60_000, 900, 3)
    second = _attempt(2, fresh=False, first=_so_far(2_000, 30_000, 100, 1), last=_so_far(1_500, 40_000, 500, 1), usage=used)
    state: Any = {"attempts": [first, second], "session_id": "ses_1", "turn_ended": 1_000.0}
    cost = session_cost(state, now=1_090.0)
    assert cost == SessionCost(fixed=26_000, history=42_000 - 26_000, idle_seconds=90.0, cached=True)


def test_a_session_that_began_in_a_later_attempt_is_measured_from_there() -> None:
    old = _attempt(1, fresh=True, first=_so_far(26_000, 0, 100, 1), last=_so_far(1_000, 90_000, 200, 1))
    new = _attempt(2, fresh=True, first=_so_far(28_000, 0, 100, 1), last=_so_far(1_000, 30_000, 200, 1), usage=_so_far(40_000, 0, 500, 2))
    cost = session_cost({"attempts": [old, new], "session_id": "ses_2"}, now=5.0)  # type: ignore[arg-type]
    assert cost == SessionCost(fixed=28_000, history=3_200, idle_seconds=None, cached=False)  # two calls, nothing from a cache


@pytest.mark.parametrize(
    "attempts",
    [
        [],
        [_attempt(1, fresh=True, first=None, last=_so_far(1_000, 29_000, 200, 1))],  # Codex: no call is told apart
        [_attempt(1, fresh=True, first=_so_far(26_000, 0, 100, 1), last=None)],
    ],
)
def test_without_the_parts_there_is_nothing_to_decide_on(attempts: list[dict[str, Any]]) -> None:
    assert session_cost({"attempts": attempts, "session_id": "ses_1", "turn_ended": 1.0}, now=2.0) is None  # type: ignore[arg-type]


def test_a_run_with_no_session_has_no_session_cost() -> None:
    first = _attempt(1, fresh=True, first=_so_far(26_000, 0, 100, 1), last=_so_far(1_000, 29_000, 200, 1))
    assert session_cost({"attempts": [first], "session_id": None}, now=2.0) is None  # type: ignore[arg-type]
