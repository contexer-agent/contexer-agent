"""Whether a repair continues the coding agent's session or starts a fresh one, by what each costs.

A session that is continued remembers what it read and tried, and every model call of the repair carries
that history again. Read from the provider's cache it is cheap; once the cache has gone cold it is paid in
full, and past a size it costs more than the fresh session's first request it would replace. The rule
here decides from four numbers the run measured, and nothing else:

* ``fixed``: the tokens of the first model call of the session (the agent's own prompt, its tools and the
  job): what any request of this agent costs before work, and what a fresh session would pay again.
* ``history``: what the session's last model call carried and wrote beyond that.
* ``idle_seconds``: the time since the session's last turn ended. A provider's cache lives for minutes.
* ``cached``: whether the session's last turn read anything from a cache. A route with none is always cold.

Its numbers are constants with names. They are first guesses from one measurement (2026-12-09: a 26k first
request, 26k read from the cache from the third call on); ``docs/production/cost.md`` §7 says how to
measure them. The rule only ever takes the same session away (``triage.py: legal_moves``): a model that
chooses the next move cannot get back what it refused.
"""

from __future__ import annotations

from pydantic import BaseModel

# Seconds a provider keeps a prompt in its cache after the last call that used it. Anthropic's default is
# 5 minutes; Azure OpenAI says 5 to 10 minutes of inactivity. A replay of the checks and the Diagnoser run
# between two coding turns, so a repair starts some of that time later than this figure is measured.
CACHE_LIFETIME_SECONDS = 300.0
# The history is "outgrown" past this many times the fixed cost: every call of the repair would carry more
# than three fresh sessions' worth of it, warm cache or not.
HISTORY_OUTGROWN = 3.0
# With a cold cache the history is "large" past this many times the fixed cost: the repair's first call
# would pay more for what the session remembers than a fresh session pays to start.
HISTORY_LARGE = 1.0
# A history of fewer tokens than this is never dropped: a fresh session reads the files again, which costs
# about as much. It matters for a lean agent, whose fixed cost (6.5k measured) is a third of this.
HISTORY_WORTH_DROPPING = 20_000


class SessionCost(BaseModel):
    """What continuing the coding agent's session would carry, as the run measured it. Built by code."""

    fixed: int
    history: int
    # None: the run does not know when the session's last turn ended (a state from before this was kept).
    idle_seconds: float | None = None
    # None: the last turn made one model call, which says nothing about a cache.
    cached: bool | None = None


class SessionChoice(BaseModel):
    """The rule's answer, and the sentence a person reads for it."""

    fresh: bool
    reason: str


def session_choice(cost: SessionCost | None) -> SessionChoice | None:
    """Continue the session or start a fresh one. None when there is nothing to decide on: the agent did not
    say its model calls apart, and the run goes on as it did before this rule (same failure again, or a
    revert, means fresh)."""
    if cost is None:
        return None
    fixed, history = _k(cost.fixed), _k(cost.history)
    if cost.history > max(HISTORY_OUTGROWN * cost.fixed, HISTORY_WORTH_DROPPING):
        reason = (
            f"The session's history ({history} tokens) has outgrown what a request costs before any work ({fixed}) "
            f"more than {HISTORY_OUTGROWN:g} times over; the next repair starts a fresh session."
        )
        return SessionChoice(fresh=True, reason=reason)
    large = cost.history > max(HISTORY_LARGE * cost.fixed, HISTORY_WORTH_DROPPING)
    waited = "" if cost.idle_seconds is None else _span(cost.idle_seconds)
    if cost.cached is False:
        cold = "its last turn read nothing from a cache"
    elif cost.idle_seconds is not None and cost.idle_seconds > CACHE_LIFETIME_SECONDS:
        cold = f"the provider's cache has likely gone cold ({waited} since the session's last model call)"
    else:
        cold = ""
    if cold and large:
        reason = (
            f"The session's history ({history} tokens) is larger than what a request costs before any work ({fixed}) "
            f"and {cold}; the next repair starts a fresh session."
        )
        return SessionChoice(fresh=True, reason=reason)
    if cold:
        why = f"{cold}, and its history ({history} tokens) is too small next to a request's own {fixed} to be worth dropping"
    else:
        size = "small next to" if not large else f"within {HISTORY_OUTGROWN:g} times"
        why = f"its history ({history} tokens) is {size} a request's own {fixed}"
        if waited:
            why += f", and the provider's cache is likely warm ({waited} since its last model call)"
    return SessionChoice(fresh=False, reason=f"Continuing the session: {why}.")


def _k(tokens: int) -> str:
    return f"{tokens / 1000:.1f}k"


def _span(seconds: float) -> str:
    minutes, secs = divmod(int(round(seconds)), 60)
    return f"{minutes}m {secs:02d}s" if minutes else f"{secs}s"
