"""What the checks before a failed one may have left in the app's data, said to a person (#537).

Seen with a new user's notes server: a right app failed "After one note the count says 1 notes" with "3 notes", because two
checks before it had added one each, and no line named ``[app] reset``. So the runner keeps which checks sent something that
can have been saved (``Saves``), and a failure that data can explain says how many there were. That is what was seen, not why
the check failed: it changes no verdict. A coding agent is told none of it, or a real fault has an excuse: the text has a
field of its own (``CheckResult.left_data``), which no summary, reason or caveat holds.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from contexer.verification.checks import Check, CheckResult

# What a person does about it. The first text of a terminal has it, and the ones after that do not say it again.
REMEDY = "Set [app] reset in contexer.toml to a command that puts the data back before each check."


def may_have_changed(who: str, *, one: bool) -> str:
    """The text of the hint beside a check and of the line at a command's end.

    "May have": a sign-in is sent like a save. "To a file or a database": what an app keeps in its memory is gone with it.
    """
    what = "it" if one else "they"
    return f"{who} may have changed the app's data, and nothing puts it back: what {what} added to a file or a database is still there. {REMEDY}"


def without_remedy(said: str) -> str:
    """``said`` for a place where ``[app] reset`` is named already."""
    return said.removesuffix(REMEDY).rstrip()


def checks_left(count: int) -> str:
    """For the end of a command: that what ``count`` checks added is still in the app's data; '' for none."""
    return may_have_changed(f"{count} check{'' if count == 1 else 's'}", one=count == 1) if count else ""


def can_be_why(result: CheckResult) -> bool:
    """Whether other data could make this failure a pass: the check met a page of the app, and that did not say what was expected.

    Not where something else is why: the app did not open or its server failed, it limited the replay or ended the session, a
    secret is not set, a step cannot be done as it is written, or an expectation could not be read at all.
    """
    if result.passed or result.limited or result.no_browser or not result.got_to or result.server_failed():
        return False
    seen = [o for o in result.outcomes if not o.passed and not o.actual.startswith("error:")]
    return bool(seen or result.missing_target or result.refused_item or result.several)


@dataclass
class Saves:
    """The checks that may have changed the app's data since it was last put back. The copies of a runner share one."""

    checks: set[tuple[str, str]] = field(default_factory=set)

    @staticmethod
    def _key(criterion_id: str, check: Check) -> tuple[str, str]:
        return criterion_id, check.model_dump_json()  # two contracts can have a check of one name

    def add(self, criterion_id: str, check: Check) -> None:
        self.checks.add(self._key(criterion_id, check))

    def before(self, criterion_id: str, check: Check) -> str:
        """Which of them ran before this replay of ``check``, for a failure of it; '' when there are none."""
        mine = self._key(criterion_id, check)
        others, itself = len(self.checks - {mine}), mine in self.checks
        if not others:
            return may_have_changed("An earlier replay of this check", one=True) if itself else ""
        who = f"{others} check{'' if others == 1 else 's'} before this one"
        return may_have_changed(f"{who} and an earlier replay of it" if itself else who, one=others == 1 and not itself)
