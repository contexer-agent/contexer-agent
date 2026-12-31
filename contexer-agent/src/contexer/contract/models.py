"""Acceptance contracts: the approved definition of "done" for one goal.

A contract is a goal plus its acceptance criteria and their executable checks.
Once a person approves it, its content hash is recorded; any later edit makes
the contract *modified*, and a modified contract is never treated as approved.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from contexer.contract.claims import Claim, unshown_claims
from contexer.contract.coverage import expects, hollow_checks, observes_nothing, smoke_check
from contexer.contract.reading import Narrowed
from contexer.contract.restyle import Restyle
from contexer.contract.unused import MAX_ASKED, UnusedField, still_unused, unused_lines
from contexer.verification.models import AcceptanceCriterion, GoalAnalysis

CONTRACT_VERSION = 1

ContractStatus = Literal["approved", "draft", "modified"]
ContractSource = Literal["llm", "rules", "user"]


class Approval(BaseModel):
    """Who approved a contract, when, and the content hash they approved."""

    by: str
    at: str
    sha256: str


class Unchecked(BaseModel):
    """A sentence the goal states in quotes that no check expects (``contract/coverage.py`` finds them)."""

    sentence: str
    # Why the Intent agent wrote no check for it, in its words. Advice: code decided the sentence is unchecked.
    reason: str = ""

    def line(self) -> str:
        return f'"{self.sentence}"' + (f" (the Intent agent's reason: {self.reason})" if self.reason else "")


class Unobservable(BaseModel):
    """A part of the goal that is not checked, because nothing in the running app shows it.

    It is the description of a check that was drafted and observed nothing of it (``contract/coverage.py:
    hollow_checks``), or what the Intent agent itself said no check can show.
    """

    description: str


class Contract(BaseModel):
    """A goal and the acceptance criteria that define it as done."""

    version: int = CONTRACT_VERSION
    # A file name under .contexer/contracts, and part of a branch name: a plain name, never a path.
    id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
    goal: str
    summary: str = ""
    criteria: list[AcceptanceCriterion] = Field(default_factory=list)
    source: ContractSource = "user"
    created_at: str = Field(default_factory=lambda: utc_now())
    # Where the goal's words came from when a person did not type them to Contexer, e.g. "GitHub issue #7".
    # Such a goal is quoted as data in every prompt (crew/untrusted.py: quoted_goal). Not part of what is approved.
    origin: str = ""
    # What the goal states in quotes and no check expected when the checks were drafted. Shown with the checks
    # before approval and in the run's last line, so "every check proven" is never read as "the whole goal".
    unchecked: list[Unchecked] = Field(default_factory=list)
    # Parts of the goal a check was drafted for that observed nothing of them. They are not criteria: they are
    # shown apart, before approval and in the run's last line, as what Contexer does not claim.
    unobservable: list[Unobservable] = Field(default_factory=list)
    # Where the checks are for the smaller of two readings of the goal, by the drafting model's own mark
    # (contract/reading.py). Shown with the checks: a person who approves them settles it (store.py: open_readings).
    narrowed: list[Narrowed] = Field(default_factory=list)
    # What is to go from the pages, and the look that comes instead: only in a contract `contexer deslop` made.
    restyle: Restyle | None = None
    # The fields of a form on the goal's page that no check used when the checks were drafted (contract/unused.py, #409).
    # A note beside the checks, in the result and in the pull request; it is no verdict and no part of the goal.
    unused_fields: list[UnusedField] = Field(default_factory=list)
    approval: Approval | None = None

    # -- identity -------------------------------------------------------------

    def content_hash(self) -> str:
        """SHA-256 of the canonical goal and criteria; what an approval covers.

        The unchecked sentences are covered too when there are any: a person approved the checks knowing
        what they leave out, and taking a sentence off the list afterwards is a change. A contract with
        none hashes as it did before the list existed, so every earlier approval still verifies. The same
        holds for the parts that are not checked because nothing in the app shows them, for the
        smaller readings of the goal, for the fields of the page no check changes, and for what is to go from the pages
        (``restyle``). Of that, what is as the model has it by default is left out: a field added to it later changes no
        earlier hash.
        """
        payload: dict[str, Any] = {
            "goal": self.goal,
            "criteria": [_criterion_payload(c) for c in self.criteria],
        }
        if self.unchecked:
            payload["unchecked"] = [u.sentence for u in self.unchecked]
        if self.unobservable:
            payload["unobservable"] = [u.description for u in self.unobservable]
        if self.narrowed:
            payload["narrowed"] = [n.model_dump() for n in self.narrowed]
        if self.restyle is not None:
            payload["restyle"] = self.restyle.model_dump(mode="json", exclude_defaults=True)
        if self.unused_fields:
            payload["unused_fields"] = [u.model_dump(exclude_defaults=True) for u in self.unused_fields]
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @property
    def status(self) -> ContractStatus:
        if self.approval is None:
            return "draft"
        return "approved" if self.approval.sha256 == self.content_hash() else "modified"

    def approved_by(self, by: str) -> Contract:
        """Return a copy approved by ``by`` at the current content hash."""
        approval = Approval(by=by, at=utc_now(), sha256=self.content_hash())
        return self.model_copy(update={"approval": approval})

    # -- conversion -----------------------------------------------------------

    def to_analysis(self) -> GoalAnalysis:
        return GoalAnalysis(
            goal=self.goal,
            summary=self.summary,
            acceptance_criteria=list(self.criteria),
            generated_by=self.source,
        )

    @classmethod
    def from_analysis(cls, analysis: GoalAnalysis, contract_id: str) -> Contract:
        return cls(
            id=contract_id,
            goal=analysis.goal,
            summary=analysis.summary,
            criteria=list(analysis.acceptance_criteria),
            source=analysis.generated_by,
            unobservable=[Unobservable(description=description) for description in analysis.unobservable],
        )

    def to_file_dict(self) -> dict[str, Any]:
        """JSON-ready dict in the on-disk format (DSL aliases, no nulls inside checks)."""
        data = self.model_dump(mode="json", exclude={"criteria"})
        if not self.unchecked:
            del data["unchecked"]  # a contract with nothing unchecked is the file it always was
        if not self.unobservable:
            del data["unobservable"]
        if not self.narrowed:
            del data["narrowed"]
        if self.restyle is None:
            del data["restyle"]
        if self.unused_fields:
            data["unused_fields"] = [u.model_dump(exclude_defaults=True) for u in self.unused_fields]
        else:
            del data["unused_fields"]
        data["criteria"] = [_criterion_payload(c) for c in self.criteria]
        return data

    def still_unused(self) -> list[UnusedField]:
        """The fields of the page's form that no check changes now."""
        return still_unused(self.unused_fields, [c.check for c in self.criteria if c.check is not None])

    def unused_lines(self, *, every: bool = False) -> list[str]:
        """A sentence for each form of the page that has a field no check changes now; ``every`` names more than the first few."""
        return unused_lines(self.still_unused(), MAX_ASKED) if every else unused_lines(self.still_unused())

    def still_unchecked(self) -> list[Unchecked]:
        """The unchecked sentences no check expects now: a check added by hand takes its sentence off."""
        checks = [c.check for c in self.criteria]
        return [u for u in self.unchecked if not expects(checks, u.sentence)]

    def unshown_claims(self) -> list[Claim]:
        """The parts of the goal that claim what no check shows (``contract/claims.py``): worked out, never stored."""
        return unshown_claims(self.goal, [c.check for c in self.criteria])

    def unchecked_lines(self) -> list[str]:
        """One line for each sentence still unchecked, with the Intent agent's reason when it gave one, then each claim no check shows."""
        return [u.line() for u in self.still_unchecked()] + [claim.line() for claim in self.unshown_claims()]

    def hollow_criteria(self) -> list[AcceptanceCriterion]:
        """The criteria whose check observes nothing of what they describe (``contract/coverage.py: hollow_checks``).

        None in a contract Contexer drafts: there they are taken out and listed in ``unobservable`` before
        the contract is shown. One written by hand, or approved by an earlier version, can still hold them.
        """
        found = hollow_checks([(c.description, c.check) for c in self.criteria])
        return [c for position, c in enumerate(self.criteria) if position in found]

    def unobservable_lines(self) -> list[str]:
        """Each part of the goal that is not checked because nothing in the app shows it, by its description."""
        listed = [u.description for u in self.unobservable]
        return [*listed, *[c.description for c in self.hollow_criteria() if c.description not in listed]]

    def nothing_tests_the_goal(self) -> bool:
        """True when parts of the goal are not checked and no check is left but a page load without errors.

        A contract whose only check is a smoke check is a contract (the goal may be that the page loads
        clean). Beside parts that were set aside, a smoke check is no evidence for the goal.
        """
        hollow = {c.id for c in self.hollow_criteria()}
        left = [c.check for c in self.criteria if c.id not in hollow]
        return bool(self.unobservable or hollow) and observes_nothing(left)

    def only_loads_the_page(self) -> bool:
        """True when all that is replayed is that the page loads without errors. That can be the whole goal: code cannot tell."""
        checks = [c.check for c in self.criteria if c.check is not None]
        return bool(checks) and observes_nothing(checks)

    def only_finds_quoted_words(self) -> list[str]:
        """The words of the goal that are all its checks look for on the page as it opens, where fixed rules wrote them (#571).

        Without a model a goal is checked by the texts it has in quotes: `The "Bill" page also shows the tip` by "Bill", which the
        page says already. A check that a person added or changed is another one, and then nothing is said.
        """
        checks = [c.check for c in self.criteria if c.check is not None and not smoke_check(c.check)]
        found = [e.target for check in checks for e in check.expect if e.kind == "visible" and e.target is not None]
        words = [target.name or target.text or "" for target in found]
        as_the_rules_do = all(not check.steps and len(check.expect) == 1 for check in checks) and len(found) == len(checks)
        quoted = all(re.search(rf"[\"'`“”‘’]\s*{re.escape(word)}\s*[\"'`“”‘’]", self.goal) for word in words)
        return words if self.source == "rules" and as_the_rules_do and quoted else []

    def what_little_it_shows(self) -> str:
        """What a person is told beside checks that may show less than the goal, or ''. Whether they do, code cannot tell."""
        if self.only_loads_the_page():
            return ONLY_LOADS
        words = self.only_finds_quoted_words()
        return ONLY_QUOTED.format(words=", ".join(f'"{word}"' for word in words)) if words else ""

    def why_it_fits_every_goal(self, judged: str = "advisory") -> str:
        """Why the page load that is its only check says nothing of this goal, or '' (#538).

        Fixed rules write that check for whatever goal, and add it to what a model returned. So it says nothing where rules
        wrote the contract, and where a model wrote no check that can run for a part of the goal, unless a judge decides that
        part (``judged`` is "block"). What a person wrote is theirs to weigh.
        """
        if not self.only_loads_the_page():
            return ""
        if self.source == "rules":
            return RULES_WROTE_IT
        without = [c.description for c in self.criteria if c.check is None]
        if self.source != "llm" or not without or judged == "block":
            return ""
        return f"the model wrote no check that can run for {numbered(without)}. What runs shows {ONLY_THE_PAGE_LOAD}"

    def describe_lines(self) -> list[str]:
        """Human-readable checklist, one criterion per line plus its check."""
        lines: list[str] = []
        for c in self.criteria:
            kind = "check" if c.check else "judged"
            lines.append(f"[{c.id}] {c.description} ({kind})")
            if c.check:
                lines.extend(f"    {line}" for line in c.check.describe_lines())
        return lines


UNCHECKED_HEADING = "Stated in the goal, checked by nothing:"


def unchecked_line(count: int) -> str:
    """What a result says next to "every check proven" when the goal states more than the checks expect."""
    if count == 1:
        return "1 sentence the goal states is checked by nothing."
    return f"{count} sentences the goal states are checked by nothing."


UNOBSERVABLE_HEADING = "Not checked: nothing in the app shows this"


def unobservable_line(count: int) -> str:
    """What a result says next to "every check proven" when parts of the goal were set aside as not observable."""
    if count == 1:
        return "1 part of the goal is not checked: nothing in the app shows it."
    return f"{count} parts of the goal are not checked: nothing in the app shows them."


# What a person can do when no check tests their goal: the "Next:" of every command that refuses it.
INSTEAD_OF_A_RUN = "state the goal as something visible in the app (a page, a message, what a button does), or do this work without Contexer."


ONLY_THE_PAGE_LOAD = "only that the page loads without errors"
# Said beside checks that are no more than that, where it can be the whole goal.
ONLY_LOADS = f"These checks show {ONLY_THE_PAGE_LOAD}. If the goal is more than that, nothing tests it."
# The same of checks that fixed rules made of the words a goal has in quotes.
ONLY_QUOTED = (
    "No model wrote these checks. They look for what the goal has in quotes, {words}, on the page as it opens, "
    "and pass where the page says that already. If the goal is more than that, nothing tests it."
)
# Why a contract that fixed rules wrote (``Contract.why_it_fits_every_goal``) is approved by nobody.
RULES_WROTE_IT = f"no check of it was written for the goal. Fixed rules wrote the one that runs, the same for every goal: it shows {ONLY_THE_PAGE_LOAD}"


def numbered(parts: Sequence[str]) -> str:
    """Parts of a goal in one line, each with its number."""
    return "; ".join(f"({number}) {part.strip().rstrip('.')}" for number, part in enumerate(parts, 1))


def unobservable_parts(parts: Sequence[str]) -> str:
    """Why nothing is run for a goal no check tests: what it is about, and its parts by name."""
    named = numbered(parts)
    return (
        "this goal is about something a browser check cannot observe, so no check is left that tests it. "
        f"Not checked, because nothing in the app shows it: {named}"
    )


def cannot_observe(parts: Sequence[str], then: str = "") -> str:
    """The same as whole sentences, with what to do instead. ``then`` is what the command did not do, in its own words."""
    why = unobservable_parts(parts)
    said = [f"{why[0].upper()}{why[1:]}.", then.strip(), f"{INSTEAD_OF_A_RUN[0].upper()}{INSTEAD_OF_A_RUN[1:]}"]
    return " ".join(part for part in said if part)


def _criterion_payload(criterion: AcceptanceCriterion) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": criterion.id,
        "description": criterion.description,
        "verification_method": criterion.verification_method,
    }
    if criterion.check is not None:
        data["check"] = criterion.check.model_dump(mode="json", by_alias=True, exclude_none=True)
    return data


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


_SLUG_STOP_WORDS = {"a", "an", "the", "and", "or", "of", "to", "in", "on", "for", "with", "that", "so", "it"}


def slugify(text: str, max_words: int = 6) -> str:
    """``"Users can complete a task!"`` -> ``"users-can-complete-task"``."""
    words = [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _SLUG_STOP_WORDS]
    return "-".join(words[:max_words]) or "contract"
