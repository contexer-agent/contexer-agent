"""What code does with a contract a model has just drafted, before anyone tries it or reads it."""

from __future__ import annotations

from collections.abc import Sequence

from contexer.contract.gone import closed_before_a_reload
from contexer.contract.models import Contract
from contexer.contract.openform import apart_from_the_form
from contexer.contract.plainrow import as_items
from contexer.contract.sendback import Drafted
from contexer.contract.unused import find_unused
from contexer.verification.models import AcceptanceCriterion


def mended(goal: str, drafts: Sequence[Drafted], seen: str | None, *, correction: str = "") -> list[list[Drafted]]:
    """What each of ``drafts`` becomes, so that a right app can pass it: a row is not asked for beside its open form
    (``openform.py``, #405). And that a form is closed is looked at before the page is opened again too (``gone.py``, #346).
    And what is looked for inside a list item that the page has as plain blocks is looked for in the ``item`` (``plainrow.py``, #437).

    ``correction`` is what a person said of the draft: who asks for a list item there gets one. ``seen`` is the page the draft was made from. The first of each is the draft itself, under its own id.
    """
    apart = apart_from_the_form(goal, [(check_id, said, as_items(check, seen, f"{goal}\n{correction}")) for check_id, said, check in drafts], seen)
    beside = iter(closed_before_a_reload([draft for parts in apart for draft in parts], goal, seen))
    return [[made for _draft in parts for made in next(beside)] for parts in apart]


def as_drafted(contract: Contract, seen: str | None) -> Contract:
    """``contract`` with its checks mended, and with the fields of the page's forms that none of them changes (``unused.py``, #409)."""
    made = _with_mended_checks(contract, seen)
    checks = [c.check for c in made.criteria if c.check is not None]
    return made.model_copy(update={"unused_fields": find_unused(checks, seen, contract.goal)})


def _with_mended_checks(contract: Contract, seen: str | None) -> Contract:
    """What a criterion is made into stands where it stood."""
    parts = iter(mended(contract.goal, [(c.id, c.description, c.check) for c in contract.criteria if c.check is not None], seen))
    made: list[AcceptanceCriterion] = []
    for criterion in contract.criteria:
        if criterion.check is None:
            made.append(criterion)
            continue
        made += [criterion.model_copy(update={"id": i, "description": d, "check": check}) for i, d, check in next(parts)]
    return contract.model_copy(update={"criteria": made})
