"""What code does with a contract a model has just drafted, before anyone tries it or reads it."""

from __future__ import annotations

from contexer.contract.models import Contract
from contexer.contract.openform import apart_from_the_form
from contexer.contract.unused import find_unused
from contexer.verification.models import AcceptanceCriterion


def as_drafted(contract: Contract, seen: str | None) -> Contract:
    """``contract`` with each check that asks for a row beside its open form as two (``openform.py``, #405), and with the
    fields of the page's forms that no check uses (``unused.py``, #409). ``seen`` is the page the draft was made from."""
    apart = _apart(contract, seen)
    checks = [c.check for c in apart.criteria if c.check is not None]
    return apart.model_copy(update={"unused_fields": find_unused(checks, seen)})


def _apart(contract: Contract, seen: str | None) -> Contract:
    """A criterion that is made into two has the second right after it."""
    drafts = [(c.id, c.description, c.check) for c in contract.criteria if c.check is not None]
    apart = apart_from_the_form(contract.goal, drafts, seen)
    if apart == drafts:
        return contract
    known = {c.id: c for c in contract.criteria}
    after: dict[str, list[AcceptanceCriterion]] = {}  # the id of a criterion of the draft -> itself, and what was taken out of it
    last = ""
    for check_id, description, check in apart:
        last = check_id if check_id in known else last
        made = known[check_id].model_copy(update={"check": check}) if check_id in known else known[last].model_copy(
            update={"id": check_id, "description": description, "check": check}
        )
        after.setdefault(last, []).append(made)
    return contract.model_copy(update={"criteria": [made for c in contract.criteria for made in after.get(c.id, [c])]})
