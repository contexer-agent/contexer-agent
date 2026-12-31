"""What the checks that ran before a failed one may have left in the app's data, said to a person (#537).

Seen with a new user's notes server: a right app failed "After one note the count says 1 notes" with "3 notes", because two
checks before it had added one each, and no line named ``[app] reset``. So the runner keeps which checks sent something that
can have been saved (``Saves``), a failure that data can explain says how many there were, and a command says once, at its
end, what to do about it. That is what was seen, not why the check failed: it changes no verdict. Both texts say "may": a
sign-in is sent like a save, and a run that goes back to an earlier attempt takes away the files that attempt had made.

No prompt and no answer to a coding agent holds them, or a real fault has an excuse: the text beside a failure has a field of
its own (``CheckResult.left_data``), which no summary, reason or caveat holds.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from contexer.verification.checks import CheckResult


def at_the_end(count: int) -> str:
    """The last word of a command of which ``count`` checks may have saved something, and the one place that says what to do."""
    return (
        f"{count} check{'' if count == 1 else 's'} may have saved something in the app's data, and it may still be there. "
        "If a check fails because of that, set [app] reset in contexer.toml to a command that puts the data back before each check."
    )


def can_be_why(result: CheckResult) -> bool:
    """Whether other data could make this failure a pass: the check met a page of the app, and that did not say what was expected.

    Not where the failure says something else: the app did not open or its server failed (which data can be behind too), it
    limited the replay or ended the session, a secret is not set, a step cannot be done as it is written, or an expectation
    could not be read at all.
    """
    if result.passed or result.limited or result.no_browser or not result.got_to or result.server_failed():
        return False
    seen = [o for o in result.outcomes if not o.passed and not o.actual.startswith("error:")]
    return bool(seen or result.missing_target or result.refused_item or result.several)


@dataclass
class Saves:
    """The checks, each as contract/check, that may have saved something since the app's data was last put back.

    By name and not by what was played, which can differ from one replay to the next. The copies of a runner share one.
    """

    checks: set[str] = field(default_factory=set)

    def before(self, check: str) -> str:
        """For a replay of ``check`` that failed: how many of them ran before it. '' when none did.

        "Ran earlier", not "before this one": in the second attempt of a run that can be one further down the list.
        """
        others, itself = len(self.checks - {check}), check in self.checks
        if others:
            who = f"{others} check{'' if others == 1 else 's'} that ran earlier{' and an earlier replay of this one' if itself else ''}"
        elif itself:
            who = "An earlier replay of this check"
        else:
            return ""
        return f"{who} may have saved something that is still in the app's data."
