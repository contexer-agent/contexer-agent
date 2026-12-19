"""A coding turn's tokens in words, by what they are paid as (issue 241).

``56.5k tokens in, 108.0k more from cache, 1.0k out, 6 model calls``

One figure for all of them read as 165.6k tokens for that turn. What went in was sent fresh and is paid in
full; what came from the cache is beside it, not part of it, and costs a fraction where the provider has a
cached rate. The run view, the summary of a run, ``runs show`` and ``runs --stats`` all word a usage here,
from what an event or a ``run.json`` holds (``agents/base.py: TokenCounts``, as a mapping). A part that was
not reported is left out: it is never shown as 0.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

# The parts of a usage that are counts of tokens, as run.json names them.
PARTS = ("input", "cache_read", "cache_write", "output")


def count(n: int) -> str:
    """``950``, ``12.4k``, ``2.2M``: a count of tokens, short enough for a status line."""
    if n < 1000:
        return str(n)
    return f"{n / 1000:.1f}k" if n < 999_950 else f"{n / 1_000_000:.1f}M"


def usage_of(usage: Any) -> dict[str, int] | None:
    """``usage`` as counts, when it is one with any token in it; None for anything else.

    It comes from an event or from a file a person can edit: what is not a whole number of zero or more is
    not counted. ``calls`` is there only when it was said."""
    if not isinstance(usage, dict):
        return None
    found = {name: _whole(usage.get(name)) or 0 for name in PARTS}
    if not any(found.values()):
        return None
    calls = _whole(usage.get("calls"))
    return {**found, "calls": calls} if calls else found


def usage_parts(usage: Any, exact: bool = False) -> list[str]:
    """The parts of a usage, the ones to keep longest first: a line with no room drops them from the end.

    What was written to a cache was sent fresh, so it is in what went in. ``exact``: every digit (``56,531``),
    for a table; else short (``56.5k``), for a line."""
    found = usage_of(usage)
    if found is None:
        return []
    said = (lambda n: f"{n:,}") if exact else count
    parts = [f"{said(found['input'] + found['cache_write'])} tokens in"]
    if found["cache_read"]:
        parts.append(f"{said(found['cache_read'])} more from cache")
    parts.append(f"{said(found['output'])} out")
    calls = found.get("calls")
    if calls:
        parts.append(f"{calls:,} model call{'' if calls == 1 else 's'}")
    return parts


def usage_words(usage: Any, exact: bool = False) -> str:
    """The usage as one phrase; "" when it is none."""
    return ", ".join(usage_parts(usage, exact))


def add_up(turns: Iterable[tuple[Any, Any]]) -> tuple[dict[str, int], int, int, int]:
    """Turns, each as its usage and its total, added up.

    Returns the parts of the turns that said them (empty when none did), every token of every turn that said
    any, and for the turns that said a total and no parts: how many they are and their tokens. The model
    calls are in the parts only when every one of those turns said them (Codex does not): a sum of some is
    not the number of calls.
    """
    parts: dict[str, int] = {}
    every = unsplit_turns = unsplit_tokens = 0
    calls_said = True
    for usage, tokens in turns:
        found = usage_of(usage)
        total = _whole(tokens) or 0
        if found is not None:
            for name, value in found.items():
                parts[name] = parts.get(name, 0) + value
            calls_said = calls_said and "calls" in found
            every += sum(found[name] for name in PARTS)
        elif total:
            every += total
            unsplit_turns += 1
            unsplit_tokens += total
    if not calls_said:
        parts.pop("calls", None)
    return parts, every, unsplit_turns, unsplit_tokens


def turns_words(turns: Iterable[tuple[Any, Any]], exact: bool = False) -> str:
    """What some turns used, in words: their parts added up, and beside them the turns that said only a total.

    ``12.4k tokens`` when no turn said the parts (an older ``run.json``); "" when no turn said anything."""
    parts, _, unsplit_turns, unsplit_tokens = add_up(turns)
    return sum_words(parts, unsplit_turns, unsplit_tokens, exact)


def sum_words(parts: dict[str, int], unsplit_turns: int, unsplit_tokens: int, exact: bool = False) -> str:
    """What :func:`add_up` found, in words (see :func:`turns_words`)."""
    said = (lambda n: f"{n:,}") if exact else count
    if not parts:
        return f"{said(unsplit_tokens)} tokens" if unsplit_tokens else ""
    words = usage_words(parts, exact)
    if unsplit_turns:
        words += f" · {said(unsplit_tokens)} tokens of {unsplit_turns} turn{'' if unsplit_turns == 1 else 's'} not told apart"
    return words


_PHASE_WORDS = (("baseline", "baseline"), ("turns", "coding turns"), ("replays", "replays"), ("review", "review"))


def _waited(waits: Any) -> dict[str, float]:
    """The phases of ``waits`` (an outcome's ``limit_waits``, or what a ``run.json`` holds there) with a second or more."""
    if not isinstance(waits, dict):
        return {}
    return {name: float(seconds) for name, seconds in waits.items() if isinstance(seconds, (int, float)) and seconds >= 1.0}


def phase_words(phases: Any, total: float, waits: Any = None) -> str:
    """``baseline 1m 35s · coding turns 4m 00s · replays 19m 10s · review 31s · the rest 8m 43s``, or '' when no time was kept.

    ``phases`` is what a run's outcome or its ``run.json`` holds, ``total`` the run's whole duration. The rest is
    what no phase holds: waiting for a person, the app starting, Contexer's own agents. It is said from a second up.
    ``waits`` is the part of a phase its checks waited for the app's rate limit (``limit_waits``, #302):
    ``replays 4m 49s, of which 2m 18s waiting for the app's rate limit``.
    """
    from contexer.cli import term  # the one way a duration is written

    if not isinstance(phases, dict):
        return ""
    named = [(name, words, float(phases[name])) for name, words in _PHASE_WORDS if isinstance(phases.get(name), (int, float))]
    if not named:
        return ""
    waited = _waited(waits)
    spent = [(words, seconds) for _name, words, seconds in named]
    parts = [
        f"{words} {term.duration(seconds)}"
        + (f", of which {term.duration(waited[name])} waiting for the app's rate limit" if name in waited else "")
        for name, words, seconds in named
    ]
    rest = float(total or 0.0) - sum(seconds for _, seconds in spent)
    if rest >= 1.0:
        parts.append(f"the rest {term.duration(rest)}")
    return " · ".join(parts)


def limit_hint(waits: Any, pace: Any) -> str:
    """What to set when a run's checks waited for the app's rate limit, or '' when they did not (#302).

    ``pace`` is the pause between checks the run learned (``check_pace``): the hint names it as the value.
    """
    if not _waited(waits):
        return ""
    learned = math.ceil(pace) if isinstance(pace, (int, float)) and not isinstance(pace, bool) and 1 <= pace <= 60 else 0
    setting = f"[checks] pause = {learned}" if learned else "[checks] pause"
    return (
        f"The app limits requests. {setting} in contexer.toml (seconds) spaces the checks from the first replay on, "
        "so none is stopped by the limit; or raise the limit for the test account."
    )


def _whole(value: Any) -> int | None:
    """``value`` when it is a whole number of zero or more; None for anything else (True is not a count)."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
