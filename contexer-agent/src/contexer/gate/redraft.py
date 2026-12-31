"""One more draft for checks whose steps name what the page does not have (#287).

Seen live: a draft filled ``placeholder "Search opportunities"`` on a page whose one field has another
placeholder. The replay before approval said four of five checks could not run, and the draft was saved as
it was; the same goal drafted again minutes later used the real names.

After that replay, the steps that could not find their target go back to the drafting model once
(``MAX_REDRAFTS``), each with the line the replay printed for it: what the page has instead. Everything else
is code:

- Which steps go back: a step, never an expectation (what a check expects and the page does not have may be
  what the goal adds), and never a step on something the goal itself names, alone or with the name of a row.
- What may come back: the same check with other targets (``renames_only``). The same steps with the same
  values, the same expectations, and an expectation's target changed only where a step's was, the same way.
  A model that answers with fewer steps, weaker expectations or another check changes nothing.
- Which draft is kept: the redraft is replayed, and kept only when fewer of its steps could not find their
  target. Otherwise the first draft and its replay stand, and the line says the redraft did not help.

No model is asked whether anything passed. A goal from text anyone could write (an issue) is not redrafted:
its steps are not replayed a second time before a person approved them.

When every step found its target, the one redraft goes to what code read in the draft instead (#299): an
expectation that cannot fail, and what the checks leave out together (``contract/sendback.py``). There too
the model proposes and code decides: ``settle`` takes a flagged check back only with the same steps and
nothing that could fail taken out, a check no correct app can pass (#312) with other steps when that leaves
it unflagged, and a new check only when it closes a gap. The draft that is kept is
replayed, so what a person sees tried is the draft they are shown. It is one redraft, never both.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from contexer.contract import Contract
from contexer.contract.drafted import as_drafted
from contexer.contract.lint import approval_flags
from contexer.contract.sendback import Drafted, ask_text, notes, settle
from contexer.gate.models import RunResult
from contexer.pagefacts import PageRow, rows_in
from contexer.verification.checks import Check, CheckResult, Locator, whole_words
from contexer.verification.models import AcceptanceCriterion
from contexer.workflow.criteria import GoalAnalyzer, page_data

# How many times a draft goes back to the model after its replay. One pass is made below, and the line a
# person reads says "once": a second would be another replay of unapproved steps and another model call.
MAX_REDRAFTS = 1

_STEP = re.compile(r"^step (\d+) '")
_QUOTED = re.compile(r"[\"“'‘`]([^\"”'’`\n]{2,40})[\"”'’`]")

Trial = Callable[[Contract], Awaitable[RunResult | None]]


@dataclass(frozen=True)
class MissedStep:
    """A step of a draft that could not find its target when the draft was tried on the app."""

    criterion_id: str
    step: int  # its place in the check, from 1
    line: str  # the step in the check's own words
    near: str  # what the page has instead: text from the page, one line, masked (verification/near.py)


@dataclass(frozen=True)
class Tried:
    """The draft that is kept, its replay, and what a person is told when it was drafted once more ('' when not)."""

    contract: Contract
    preview: RunResult | None
    line: str = ""


def _results(preview: RunResult | None) -> dict[str, CheckResult]:
    if preview is None:
        return {}
    return {
        r.criterion_id: r.check_result
        for outcome in preview.contracts
        for r in (outcome.verification.criteria_results if outcome.verification else [])
        if r.check_result is not None
    }


def _not_found(contract: Contract, preview: RunResult | None) -> list[tuple[MissedStep, Locator]]:
    """Every step of ``contract`` whose target the replay did not find on the page, with that target."""
    results = _results(preview)
    found: list[tuple[MissedStep, Locator]] = []
    for criterion in contract.criteria:
        result = results.get(criterion.id)
        if criterion.check is None or result is None or result.passed or result.limited:
            continue  # a replay the app's rate limit stopped says nothing about the page
        at = _STEP.match(result.failed_step or "")
        if at is None or not result.missing_target:
            continue  # an expectation that found nothing, or a step that failed another way
        position = int(at.group(1))
        if not 1 <= position <= len(criterion.check.steps):
            continue
        step = criterion.check.steps[position - 1]
        if step.target is not None:
            found.append((MissedStep(criterion.id, position, step.describe(), result.near), step.target))
    return found


def _folded(text: str) -> str:
    return " ".join(text.lower().split())


def _goal_names(target: Locator, goal: str, rows: Sequence[PageRow] = ()) -> bool:
    """Whether the goal itself says the name ``target`` is found by: then it is what the goal adds.

    So is a control the goal puts on every item, with the name of one of ``rows`` in it: "Edit Car loan" for an "Edit"
    (#404). Not where that row has an "Edit" now: the check has it by another name, and the page's is the right one.
    """
    name = _folded(target.name or target.text or target.label or target.placeholder or target.test_id or "")
    if len(name) >= 2 and name in _folded(goal):
        return True
    quoted = {_folded(said) for said in _QUOTED.findall(goal)}
    for row in rows:
        said = _folded(whole_words(row.name).sub(" ", name)).strip(" :-–—,")
        if said in quoted and said != name and not any(whole_words(said).search(control) for control in row.controls):
            return True
    return False


def missed_steps(contract: Contract, preview: RunResult | None, seen: str = "") -> list[MissedStep]:
    """The steps of ``contract`` that go back to the model: not found on the page (``seen``), and not named by the goal."""
    return [step for step, target in _not_found(contract, preview) if not _goal_names(target, contract.goal, rows_in(seen))]


def _key(target: Locator | None) -> str:
    return target.model_dump_json() if target is not None else ""


def renames_only(first: Check, second: Check) -> bool:
    """Whether ``second`` is ``first`` with other targets and nothing else changed.

    The steps are the same actions with the same values in the same order. A target that changed, changed
    the same way in every step that has it. The expectations are the same, and one reads another element
    only where it read a step's element that was renamed, and then the element it was renamed to.
    """
    if first == second or (first.login, first.data) != (second.login, second.data):
        return False
    if len(first.steps) != len(second.steps) or len(first.expect) != len(second.expect):
        return False
    renamed: dict[str, str] = {}
    for old, new in zip(first.steps, second.steps, strict=True):
        if (old.action, old.value) != (new.action, new.value) or (old.target is None) != (new.target is None):
            return False
        if renamed.setdefault(_key(old.target), _key(new.target)) != _key(new.target):
            return False
    for old_e, new_e in zip(first.expect, second.expect, strict=True):
        apart = {"target", "before", "within"}
        if old_e.model_dump(exclude=apart) != new_e.model_dump(exclude=apart):
            return False
        for was, now in ((old_e.target, new_e.target), (old_e.before, new_e.before), (old_e.within, new_e.within)):
            if renamed.get(_key(was), _key(was)) != _key(now):
                return False
    return True


def _steps(count: int) -> str:
    return "1 step" if count == 1 else f"{count} steps"


def _not_kept(first: Contract, preview: RunResult | None, said: str, why: str) -> Tried:
    return Tried(first, preview, f"{said} The redraft did not help ({why}), so the first draft is kept and shown as it was tried.")


async def redraft_once(
    analyzer: GoalAnalyzer,
    contract: Contract,
    preview: RunResult | None,
    trial: Trial,
    *,
    ui_snapshot: str = "",
    secrets: Sequence[str] = (),
    origin: str = "",
    on_ask: Callable[[], None] = lambda: None,
) -> Tried:
    """``contract`` and its replay ``preview``, or the redraft and its replay when that one is better.

    ``trial`` replays a draft on the app as it is (``None`` when it could not). ``ui_snapshot`` is what the
    draft was given of the app's pages, ``secrets`` what is masked in what the model is sent, ``origin`` where
    a goal nobody typed came from. ``on_ask`` is called before the model is asked. Nothing here raises: a redraft
    must never cost a person their draft.
    """
    missed = missed_steps(contract, preview, ui_snapshot)
    if analyzer.llm_provider is None or contract.source == "rules" or origin.strip() or contract.origin.strip():
        return Tried(contract, preview)
    if not missed:
        return await _flags_once(analyzer, contract, preview, trial, ui_snapshot=ui_snapshot, secrets=secrets, origin=origin, on_ask=on_ask)
    said = f"Redrafted once: {_steps(len(missed))} named what the page does not have."
    checks = {c.id: c.check for c in contract.criteria if c.check is not None}
    asked = [(m.criterion_id, checks[m.criterion_id], m.line, m.near) for m in missed]
    on_ask()
    try:
        answered = await analyzer.correct_targets(contract.goal, asked, ui_snapshot, secrets, origin)
    except Exception:  # noqa: BLE001 - no answer is no correction; the first draft stands
        answered = {}
    usable = {criterion_id: check for criterion_id, check in answered.items() if criterion_id in checks and renames_only(checks[criterion_id], check)}
    if not usable:
        return _not_kept(contract, preview, said, "the model gave no correction that only renames targets")
    criteria = [c.model_copy(update={"check": usable[c.id]}) if c.id in usable else c for c in contract.criteria]
    redrafted = as_drafted(contract.model_copy(update={"criteria": criteria}), ui_snapshot or None)
    try:
        again = await trial(redrafted)
    except Exception:  # noqa: BLE001 - a replay that broke proves nothing about the redraft
        again = None
    if again is None or again.decision.outcome == "error":
        return _not_kept(contract, preview, said, "it could not be tried on the app")
    before, after = len(_not_found(contract, preview)), len(_not_found(redrafted, again))
    if after >= before:
        return _not_kept(contract, preview, said, f"{_steps(after)} still could not run")
    left = f"{_steps(after)} still could not run" if after else "every step found its target"
    return Tried(redrafted, again, f"{said} The redraft is kept: {left}.")


def _flag_count(count: int) -> str:
    return "1 flag" if count == 1 else f"{count} flags"


async def _flags_once(
    analyzer: GoalAnalyzer,
    contract: Contract,
    preview: RunResult | None,
    trial: Trial,
    *,
    ui_snapshot: str,
    secrets: Sequence[str],
    origin: str,
    on_ask: Callable[[], None],
) -> Tried:
    """The one redraft, spent on what code read in the draft: an expectation that cannot fail, a shape no check has."""
    seen = ui_snapshot or None
    drafts: list[Drafted] = [(c.id, c.description, c.check) for c in contract.criteria if c.check is not None]
    asked = notes(contract.goal, drafts, seen)
    if not asked:
        return Tried(contract, preview)
    said = f"Redrafted once: {_flag_count(len(asked))} said what the checks cannot see."
    on_ask()
    try:
        answered = await analyzer.answer_flags(contract.goal, ask_text(asked, drafts, page_data), ui_snapshot, secrets, origin)
    except Exception:  # noqa: BLE001 - no answer is no correction; the first draft stands
        answered = []
    settled = settle(contract.goal, drafts, answered, seen)
    # ``settle`` takes only what closes something. The number of flags does not say it: a check that closes one may reveal another (#326).
    if settled == drafts:
        return _not_kept(contract, preview, said, "the model gave nothing that takes a flag away without weakening a check")
    checks = {check_id: check for check_id, _d, check in settled}
    known = {c.id for c in contract.criteria}
    criteria = [c.model_copy(update={"check": checks[c.id]}) if c.id in checks else c for c in contract.criteria]
    criteria += [
        AcceptanceCriterion(id=check_id, description=description, verification_method="interactive_test", check=check)
        for check_id, description, check in settled
        if check_id not in known
    ]
    redrafted = as_drafted(contract.model_copy(update={"criteria": criteria}), seen)  # the new ones too
    again: RunResult | None = None
    if preview is not None:  # the first draft was tried: the one that is shown must be the one that was tried
        try:
            again = await trial(redrafted)
        except Exception:  # noqa: BLE001 - a replay that broke proves nothing about the redraft
            again = None
        if again is None or again.decision.outcome == "error":
            return _not_kept(contract, preview, said, "it could not be tried on the app")
    # What the person is shown, also what goes back to no model (#497), and the fields no check changes, which are said apart.
    left = len(approval_flags(redrafted, seen)) + sum(note.of_the_page for note in notes(contract.goal, settled, seen))
    return Tried(redrafted, again, f"{said} The redraft is kept: {'no flag is' if not left else _flag_count(left) + (' is' if left == 1 else ' are')} left.")
