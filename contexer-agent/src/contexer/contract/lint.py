"""Checks that pass whatever the code does, found by reading the check.

A check is proof only if it could have failed. Seen in a live run, four of eight drafted checks could not:
one typed into a box, cleared it and expected the box to be empty; one selected three sort orders and
expected the last to be selected; one pressed a chip twice and expected it not to be pressed; one typed a
filter, pressed "Clear filters" and expected the box to be empty, and never looked at the empty state it was
written for. They were shown for approval like any other check.

Whether a check has one of these shapes is a question about its steps and its expectations, so code answers
it and no model is asked. A flag is said beside the check wherever checks are read before approval. It does
not block: a person may know that reading a field back is the point. The rule is narrow on purpose, and a
check that reads anything else its steps could change gets no flag. Neither does a field the app empties
(type a task, press Enter, expect the box to be empty: that fails when the app does not clear it), nor a
page load that expects no errors under a description that says just that (``coverage.py`` calls it an
honest smoke check, and takes out the ones whose description claims more).

Two flags are about one expectation, not the whole check, and name it (#278). A read-back beside
expectations that read something else: the check can fail, that expectation cannot. And an attribute that
states its own verdict (``data-company-order-valid="true"``, ``data-sort-order="company-asc"``) where no page
the draft was given has the attribute or the test id it is read from: a coding agent passes it by writing
the attribute, whatever the list looks like. Which pages a draft was given is known only where it was just
drafted; the text of those pages is passed in as ``seen``. Without it (``contract approve`` on a contract
drafted earlier, a draft from the goal alone, a page cut at its size limit) the verdict shape is still
flagged, in words that claim less: the flag is shown and never refuses, so saying it costs a line, and not
saying it would leave the one place a contract is approved by hand without it.
"""

from __future__ import annotations

import re

from contexer.contract.coverage import about_loading_or_errors, smoke_check
from contexer.contract.models import Contract
from contexer.verification.checks import Check, Expectation, Step

READS_BACK = "it only reads back what its own steps typed or selected, so it passes whatever the app does with that"
UNDONE = "its steps put the control back as it began and it reads only that control, so nothing the steps did in between is looked at"
ONLY_NO_ERRORS = "it expects only that nothing errors, so it passes whatever the page shows"

READS_BACK_ONE = "only reads back what a step of this check typed or selected, so this one expectation passes whatever the app does with that"
NO_PAGE_HAS = "on no page the draft read"
WRITES_IT = "and the value is a verdict, so a coding agent passes this by writing the attribute, whatever the page shows"
MAY_BE_WRITTEN = "the value is a verdict, so unless the app already sets it from what it shows, a coding agent passes this by writing the attribute"

# A value that says how it went instead of what is there. A compound is one when any of its words is:
# "company-asc", "is-sorted", "date_desc".
_VERDICTS = frozenset("true false valid invalid sorted unsorted ascending descending asc desc ok yes no pass passed correct".split())
_VALUE_WORD = re.compile(r"[a-z0-9]+")
_TEST_ID_IN_CSS = re.compile(r"""data-testid\s*=\s*["']?([^"'\]\s]+)""")
# Where a page's text was cut at its size limit (observer/playwright.py): what is not in it may be on the page.
_CUT_SHORT = "(truncated)"

# The states a press switches on and a second press switches off.
_TOGGLE_ATTRIBUTES = {"aria-pressed", "aria-checked", "aria-expanded", "aria-selected", "data-state"}
_PRESSES = {"click", "check", "uncheck"}
# A control whose own name says it puts things back: pressing it after typing is the release of the press.
_PUTS_BACK = re.compile(r"\b(clear|reset|undo)\b", re.IGNORECASE)
# How a flag line starts wherever a check is described, in the column of `do:` and `expect:`.
FLAG_LABEL = "flag:   "


def check_flags(check: Check, description: str = "", *, seen: str | None = None, goal: str = "") -> list[str]:
    """Why ``check`` may pass whatever the code does; empty when it reads anything its steps could change.

    ``description`` is what the check is said to prove. A bare page load that expects no errors is not
    flagged under a description that claims only that.

    ``no_errors`` reads nothing of what a goal describes, so it is left out before the others are looked at:
    every expectation that is left must be one of the shapes for the check as a whole to be flagged.

    ``seen`` is the text of the pages the draft was given and ``goal`` the goal it was drafted for: an
    attribute or a test id found in either is not called invented. ``seen`` of None or nothing: not known.
    """
    reads = [e for e in check.expect if e.kind != "no_errors"]
    if not reads:
        honest = smoke_check(check) and bool(description.strip()) and about_loading_or_errors(description)
        return [] if honest else [ONLY_NO_ERRORS]
    back = [e for e in reads if _reads_back(check.steps, e)]
    if len(back) == len(reads):
        flags = [READS_BACK]
    elif all(e in back or _undone(check.steps, e) for e in reads):
        flags = [UNDONE]
    else:  # the check reads something else as well: only these expectations cannot fail
        flags = [f'"{e.describe()}" {READS_BACK_ONE}' for e in back]
    flags += [flag for flag in (_states_its_verdict(e, seen, goal) for e in reads) if flag]
    return list(dict.fromkeys(flags))


def is_verdict(value: str) -> bool:
    """True when ``value`` says how it went (``true``, ``sorted``, ``company-asc``) and not what is there."""
    return any(word in _VERDICTS for word in _VALUE_WORD.findall(value.lower()))


def _named(name: str, text: str) -> bool:
    """Whether ``name`` stands in ``text`` as a whole name: ``data-sort`` is not in ``data-sort-order``."""
    return re.search(rf"(?<![\w-]){re.escape(name.lower())}(?![\w-])", text.lower()) is not None


def _states_its_verdict(expectation: Expectation, seen: str | None, goal: str) -> str:
    """The flag for an attribute expectation that states a verdict nothing the draft read has; '' for none.

    Only an attribute the app makes up (``data-*``): ``aria-sort`` or ``aria-pressed`` is a state the browser
    defines and a screen reader reads, and no page text lists those. The kind is compared as a word, so an
    expectation kind this module does not know is never looked at here.
    """
    attribute = (expectation.attribute or "").strip().lower()
    if expectation.kind != "attribute" or not attribute.startswith("data-") or attribute == "data-testid":
        return ""
    said = next((v for v in (expectation.equals, expectation.contains, expectation.matches) if v is not None and is_verdict(v)), None)
    if said is None or _named(attribute, goal):
        return ""
    subject = f'attribute "{expectation.attribute}" expected to say "{said}"'
    pages = (seen or "").strip()
    if not pages or _CUT_SHORT in pages:
        return "" if _named(attribute, pages) else f"{subject}: {MAY_BE_WRITTEN}"
    test_id = _test_id(expectation)
    missing = [] if _named(attribute, pages) else ["the attribute"]
    if test_id and not (_named(test_id, goal) or f'data-testid="{test_id}"'.lower() in pages.lower()):
        missing.append(f'test id "{test_id}"')
    if not missing:
        return ""
    return f"{subject}: {' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} {NO_PAGE_HAS}, {WRITES_IT}"


def _test_id(expectation: Expectation) -> str:
    """The test id an expectation's target is found by, also when it is written as a css selector."""
    target = expectation.target
    if target is None:
        return ""
    if target.test_id:
        return target.test_id
    found = _TEST_ID_IN_CSS.search(target.css or "")
    return found.group(1) if found else ""


def _reads_back(steps: list[Step], expectation: Expectation) -> bool:
    """True when ``expectation`` holds for the very text the last ``fill`` or ``select`` on its target gave."""
    if expectation.kind not in ("value", "text") or expectation.changed is not None:
        return False
    given = [s.value for s in steps if s.action in ("fill", "select") and s.target == expectation.target]
    return bool(given) and given[-1] is not None and expectation.compare(given[-1])


def _undone(steps: list[Step], expectation: Expectation) -> bool:
    """True when ``expectation`` reads a control the steps changed and put back themselves.

    Pressed an even number of times and asked for its state; or typed into, then a control named for clearing
    is pressed, and the field is expected to be empty. A field the app empties on its own is not this.
    """
    on_target = [s for s in steps if s.target is not None and s.target == expectation.target]
    state = expectation.kind in ("checked", "unchecked") or (
        expectation.kind == "attribute" and (expectation.attribute or "").lower() in _TOGGLE_ATTRIBUTES
    )
    if state:
        presses = sum(1 for s in on_target if s.action in _PRESSES)
        return presses >= 2 and presses % 2 == 0
    typed = [n for n, s in enumerate(steps) if s.action == "fill" and s.target == expectation.target and (s.value or "").strip()]
    if expectation.kind != "value" or not typed:
        return False
    put_back = any(s.action == "click" and _PUTS_BACK.search(_name(s)) for s in steps[typed[-1] + 1 :])
    expects_empty = expectation.equals is not None and not expectation.equals.strip()
    only_that = expectation.contains is None and expectation.matches is None and expectation.changed is None
    return put_back and expects_empty and only_that


def _name(step: Step) -> str:
    """What the control a step acts on is called, by whichever way the step finds it."""
    target = step.target
    if target is None:
        return ""
    return " ".join(str(v) for v in (target.name, target.text, target.label, target.test_id) if v)


def contract_flags(contract: Contract, seen: str | None = None) -> dict[str, list[str]]:
    """The flagged checks of ``contract``: criterion id -> its flags. A check with none is not in it.

    ``seen``: the text of the pages the contract was just drafted from, when it was (see ``check_flags``).
    """
    found = {c.id: check_flags(c.check, c.description, seen=seen, goal=contract.goal) for c in contract.criteria if c.check is not None}
    return {criterion: flags for criterion, flags in found.items() if flags}


def flagged_lines(contract: Contract, seen: str | None = None) -> list[str]:
    """``Contract.describe_lines`` with each flag on a ``flag:`` line under the check it is about."""
    lines: list[str] = []
    for criterion in contract.criteria:
        lines.append(f"[{criterion.id}] {criterion.description} ({'check' if criterion.check else 'judged'})")
        if criterion.check is not None:
            lines.extend(f"    {line}" for line in criterion.check.describe_lines())
            lines.extend(f"    {FLAG_LABEL}{flag}" for flag in check_flags(criterion.check, criterion.description, seen=seen, goal=contract.goal))
    return lines


def flag_summary(count: int) -> str:
    """What is said where the decision is made, when ``count`` checks are flagged; '' for none."""
    if count <= 0:
        return ""
    which = "1 check is flagged" if count == 1 else f"{count} checks are flagged"
    return f"{which} above: it may prove less than it says. Approving approves the checks as they are; e edits them."
