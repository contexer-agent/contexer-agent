"""What code does with a contract a model has just drafted, before anyone tries it or reads it."""

from __future__ import annotations

from contexer.contract.models import Contract
from contexer.contract.openform import apart_from_the_form
from contexer.contract.unused import find_unused
from contexer.verification.models import AcceptanceCriterion


def as_drafted(contract: Contract, seen: str | None) -> Contract:
    """``contract`` with each check that asks for a row beside its open form taken apart (``openform.py``, #405), and with the
    fields of the page's forms that no check uses (``unused.py``, #409). ``seen`` is the page the draft was made from."""
    apart = _apart(contract, seen)
    checks = [c.check for c in apart.criteria if c.check is not None]
    return apart.model_copy(update={"unused_fields": find_unused(checks, seen)})


def _apart(contract: Contract, seen: str | None) -> Contract:
    """What a criterion is made into stands where it stood."""
    drafts = [(c.id, c.description, c.check) for c in contract.criteria if c.check is not None]
    parts = iter(apart_from_the_form(contract.goal, drafts, seen))
    made: list[AcceptanceCriterion] = []
    for criterion in contract.criteria:
        if criterion.check is None:
            made.append(criterion)
            continue
        made += [criterion.model_copy(update={"id": i, "description": d, "check": check}) for i, d, check in next(parts)]
    return contract.model_copy(update={"criteria": made})
