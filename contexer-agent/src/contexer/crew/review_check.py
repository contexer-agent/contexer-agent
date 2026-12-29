"""The Reviewer's claim as a browser check: one note, one check a model drafts, one replay code reads (#314, #262).

A model's note is advice. A unit test can back one (``crew/proofs.py``), and no unit test reaches a page: on
a real app the Reviewer said which sentence of the goal the delivered page does not do, was right, and
nothing could be done with it. Every approved check had passed, and the run ended "Succeeded".

So for the one highest note that quotes a sentence of the goal and has no test, a model (the Checker) is asked
for ONE check in the check language that fails if the note is right and passes if the sentence holds. Then
code, and no model:

1. ``refusal``: the check validates as every drafted check does, expects something that reads the page, can
   fail (``contract/lint.py``), and is built from what a person approved: its targets are targets the approved
   checks name, it opens only the pages they open, it starts from the data and the sign-in they start from,
   and a text it expects is in the goal or in an approved check. It sends no request, uploads no file and
   types no ``${SECRET}``.
2. the browser replays it on the delivered code, with the run's own session (the caller's ``replay``).
3. ``verdict``: **refuted** only when the steps ran and the browser saw an expectation not hold. A step
   whose target was not there, a 429, a lost session, a flaky pass: the check could not be run, and that
   decides nothing.

What code does not know is whether the check says what the sentence means. Step 1 keeps a model from failing a
run with a text no page has, or with a click on something nobody approved pressing. It does not keep it from
expecting, over approved targets, something the goal does not ask for. So a refuted check is never called
proof of the note without the check beside it: the run's ending says a model wrote it and nobody approved it,
shows its steps and what the browser saw, and the check is kept in the run folder and never in the contract.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from langchain_core.language_models.chat_models import BaseChatModel
from pydantic import BaseModel, Field

from contexer.contract.gaps import plain
from contexer.contract.lint import ONLY_NO_ERRORS, READS_BACK, UNDONE, cannot_fail, check_flags
from contexer.crew import proofs
from contexer.crew.base import AgentResult, AgentSpec, run_agent
from contexer.crew.budget import Budget
from contexer.crew.readtools import project_tools
from contexer.crew.untrusted import untrusted
from contexer.verification.checks import NOTE_KEYS, Check, CheckResult, Expectation, Locator, Step, knows_secrets
from contexer.workflow.criteria import CHECK_DSL_GUIDE, parse_check

if TYPE_CHECKING:
    from contexer.crew.reviewer import ReviewNote

# refused: code would not replay it (or none was handed in). not_run: the replay did not get as far as reading
# the page. refuted: the browser saw an expectation not hold. passed: it held. After the one repair:
# fixed (it holds now) or still_refuted.
CheckStatus = Literal["refused", "not_run", "refuted", "passed", "fixed", "still_refuted"]
REFUTED = ("refuted", "still_refuted")

DEFAULT_CHECKER_STEPS = 4
# The Prover's mark (crew/proofs.py: PROVER_HAND_IN_TOKENS): reading past it is the dearest and the least useful.
CHECKER_HAND_IN_TOKENS = 24_000
MAX_WHY_CHARS = 300
MAX_SAID_CHARS = 600
# How many approved checks the Checker is shown, and how many lines of a check a person is shown.
MAX_SHOWN_CHECKS = 20
MAX_SHOWN_LINES = 12
# The file the check is kept in, in the run folder, and the folder its replay's evidence goes to.
FILE = "review-check.json"
FOLDER = "review-check"
_TIMEOUT = 300.0
_PROMPT = Path(__file__).resolve().parent / "prompts" / "checker.md"
_NO_TARGETS_OF_ITS_OWN = "no approved check names"
# Steps a check nobody approved may not make: a request with any method to any path, and a file from the project.
_REFUSED_ACTIONS = ("request", "upload")


class ReviewCheck(BaseModel):
    """The check a model drafted from a note, and what code made of it. ``status`` and ``said`` are set by code only."""

    # The sentence of the goal the note quotes, as code found it.
    quote: str = ""
    # The check as it was validated, in the check language; {} when none was handed in or it did not validate.
    check: dict[str, Any] = Field(default_factory=dict)
    status: CheckStatus = "refused"
    # refused, not_run: why. refuted: the expectation and what the browser saw. '' when it passed.
    said: str = ""

    def lines(self) -> list[str]:
        """The check in the words every check is shown in (``Check.describe_lines``); none when there is no check."""
        try:
            return Check.model_validate(self.check).describe_lines()[:MAX_SHOWN_LINES] if self.check else []
        except ValueError:
            return []

    def summary(self) -> str:
        """What became of the check, in one line for the end of a run."""
        if self.status in REFUTED:
            again = " again after one repair" if self.status == "still_refuted" else ""
            return f"refuted in the browser{again}. A model drafted it and nobody approved it: read it in {FILE} in the run folder"
        if self.status == "passed":
            return "passed in the browser: the note is answered by a check that passed"
        if self.status == "fixed":
            return "refuted in the browser before the repair, and it passes after it"
        return f"could not be run{f' ({self.said})' if self.said else ''}: nothing was checked, and the verdict is the approved checks'"

    def shown(self) -> str:
        """The steps and the expectations on one line: ``do: ...; expect: ...``."""
        return "; ".join(" ".join(line.split()) for line in self.lines())


class Drafted(BaseModel):
    """The Checker's answer."""

    check: dict[str, Any] | None = Field(
        None,
        description=(
            "ONE check in the check language: {\"steps\": [...], \"expect\": [...]}. It must fail if the note is right and "
            "pass if the goal's sentence holds. Null when no check built from the approved checks' targets can show it."
        ),
    )
    why_not: str = Field("", description=f"When `check` is null: why, in one sentence of at most {MAX_WHY_CHARS} characters (more is cut).")


def checker_prompt() -> str:
    return _PROMPT.read_text(encoding="utf-8").rstrip() + "\n\n## The check language\n\n" + CHECK_DSL_GUIDE


def candidate(notes: Sequence[ReviewNote]) -> ReviewNote | None:
    """The one note a check is drafted for: a model's, high, quoting a sentence of the goal, with no test and no check.

    High after ``crew/reviewer.py: _accepted``: code found the line it quotes in the changed file and the
    sentence in the goal, a drafted behaviour or an approved check. A note the Prover wrote a test for has its
    answer from that test. The first in the order the notes are in: one note for one review.
    """
    for note in notes:
        if (
            note.source == "reviewer"
            and note.severity == "high"
            and note.goal_says
            and note.proof is None
            and note.check is None
            and not note.backed
        ):
            return note
    return None


def _flat(text: str) -> str:
    return " ".join(str(text).split()).lower()


def _same(target: Locator) -> str:
    return json.dumps(target.model_dump(exclude_none=True), sort_keys=True)


def _named(check: Check) -> list[Locator]:
    """Every element ``check`` names, each on its own: its targets without where they are, and what they are inside.

    ``button "Add note" in article "Card 1"`` names two elements. A check drafted from the approved ones may
    put two of their elements together (the same button, in another card they name); it may name no third.
    """
    found = [s.target for s in check.steps] + [t for e in check.expect for t in (e.target, e.before, e.within)]
    named = [t for t in found if t is not None]
    return [t.model_copy(update={"within": None}) for t in named] + [t.within for t in named if t.within is not None]


def _unknown_key(raw: Any) -> str:
    """The first key of ``raw`` the check language does not have. This check is refused for one, a drafted one goes back."""
    if not isinstance(raw, dict):
        return ""
    for key in raw:
        if key not in Check.model_fields and not str(key).startswith(NOTE_KEYS):
            return str(key)
    parts: list[tuple[type[BaseModel], Any]] = [(Step, raw.get("steps")), (Expectation, raw.get("expect"))]
    for model, items in parts:
        known = {*model.model_fields, *(field.alias for field in model.model_fields.values() if field.alias), "within"}
        for item in items if isinstance(items, list) else []:
            for key in item if isinstance(item, dict) else []:
                if key not in known and not str(key).startswith(NOTE_KEYS):
                    return str(key)
    return ""


def refusal(raw: Any, approved: Sequence[Check], texts: Sequence[str]) -> tuple[Check | None, str]:
    """(the check code will replay, '') or (None, why it will not). Nothing is opened and nothing is run here.

    ``approved`` is the checks a person approved for this goal; ``texts`` the goal, the sentence the note
    quotes and the approved checks' descriptions. A model wrote ``raw`` and may be trying to fail a run that
    is right, or to make the browser do something nobody asked for:

    * a key the language does not have, a check that does not validate, and one with no expectation are refused;
    * ``no_errors`` is taken out: a console error is no reading of a sentence of the goal. Nothing left: refused;
    * a ``request`` or ``upload`` step, a ``${NAME}`` value, a ``goto`` to a page no approved check opens, and a
      sign-in or starting data other than the approved checks' are refused;
    * every element it names (a target without where it is, and what a target is inside) is one an approved
      check names, spelled the same. It may put two of them together, and it may name no third;
    * a text or value it expects is in ``texts``, in an approved check, or is what its own steps typed;
    * a check the cannot-fail reading flags (``contract/lint.py``) is refused: it would always "answer" the note.
    """
    if raw is None:
        return None, "no check was handed in"
    if not isinstance(raw, dict):
        return None, "the check is not an object with steps and expectations"
    unknown = _unknown_key(raw)
    if unknown:
        return None, f'"{unknown}" is not a key of the check language'
    if not raw.get("expect"):
        return None, 'the check has no "expect": it expects nothing, so it could not fail'
    steps = raw.get("steps")
    for step in steps if isinstance(steps, list) else []:
        action = str(step.get("action") or "").strip().lower() if isinstance(step, dict) else ""
        if action in _REFUSED_ACTIONS:
            return None, f"a `{action}` step: a check nobody approved sends no request and uploads no file"
    check = parse_check("review-check", raw)
    if check is None:
        return None, "the check is not valid in the check language"
    check = check.model_copy(update={"expect": [e for e in check.expect if e.kind != "no_errors"]})
    if not check.expect:
        return None, "the check expects only that nothing errors: it reads nothing of what the sentence says"
    for step in check.steps:
        if "${" in (step.value or ""):
            return None, "a step types a ${NAME} value: a check nobody approved is given no secret"
    opened = {(s.value or "").strip() for c in approved for s in c.steps if s.action == "goto"}
    for step in check.steps:
        if step.action == "goto" and (step.value or "").strip() not in opened:
            return None, f"it opens {step.value}, which no approved check opens"
    if check.login is not None and check.login not in {c.login for c in approved}:
        return None, 'its "login" is not how any approved check starts'
    if check.data is not None and check.data not in {c.data for c in approved}:
        return None, 'its "data" is starting data no approved check starts from'
    known = {_same(target) for c in approved for target in _named(c)}
    for target in _named(check):
        if _same(target) not in known:
            return None, f"{target.describe()}: {_NO_TARGETS_OF_ITS_OWN} that, so it is not known to be on the page"
    held = [_flat(said) for text in texts for said in (text, plain(text))]  # a page shows no Markdown marks
    held += [_flat(value) for c in approved for value in _values(c)]
    held += [_flat(step.value or "") for step in check.steps if step.action in ("fill", "select")]
    for expectation in check.expect:
        for value in (expectation.equals, expectation.contains, expectation.matches):
            wanted = _flat(value or "")
            if wanted and not wanted.replace(".", "").replace(",", "").isdigit() and not any(wanted in text for text in held):
                return None, f'it expects "{value}", which neither the goal nor an approved check says'
    # The flags that say the check passes whatever the code does; the ones about names and pages are for a draft.
    flags = [flag for flag in check_flags(check) if flag in (READS_BACK, UNDONE, ONLY_NO_ERRORS)]
    flags += [flag for _expectation, flag in cannot_fail(check)]
    if flags:
        return None, f"it cannot fail: {flags[0]}"
    return check, ""


def _values(check: Check) -> list[str]:
    """Every text ``check`` types or expects: what a check drafted from it may expect too."""
    said = [step.value or "" for step in check.steps if step.action in ("fill", "select")]
    said += [value or "" for e in check.expect for value in (e.equals, e.contains, e.matches)]
    said += [value or "" for target in _named(check) for value in (target.name, target.text, target.label, target.placeholder)]
    return [value for value in said if value.strip()]


def verdict(result: CheckResult | None) -> tuple[CheckStatus, str]:
    """What one replay says: (``refuted`` | ``passed`` | ``not_run``, what was seen or why nothing was).

    Refuted is the narrow one: every step ran, the app did not stop the replay, and the browser read an
    expectation and saw it not hold. Everything else that is not a plain pass decided nothing.
    """
    if result is None:
        return "not_run", "the app was not running, or the replay could not sign in"
    if result.passed:
        if result.flaky:
            return "not_run", "it failed on the first replay and passed on the second: a flaky check answers nothing"
        return "passed", ""
    if result.failed_step or result.blocked:
        return "not_run", _cut(f"a step could not be done ({result.failed_step or 'its target was not on the page'})")
    if result.limited:
        return "not_run", _cut(result.limit_reason() or "the app stopped the replay")
    failed = [outcome for outcome in result.outcomes if not outcome.passed]
    if not failed:
        return "not_run", "the replay ended before any expectation was read"
    first = failed[0]
    return "refuted", _cut(f"expected: {first.description}; the browser saw: {first.actual or 'it did not hold'}")


def _cut(text: str) -> str:
    return " ".join(text.split())[:MAX_SAID_CHARS]


Replay = Callable[[Check], Awaitable[CheckResult | None]]


@knows_secrets
async def prove_in_browser(
    notes: Sequence[ReviewNote],
    model: BaseChatModel,
    replay: Replay,
    *,
    goal: str,
    approved: Sequence[tuple[str, str, Check]],
    project_dir: Path,
    run_dir: Path | None = None,
    budget: Budget | None = None,
    secrets: Sequence[str] = (),
    max_steps: int = DEFAULT_CHECKER_STEPS,
) -> tuple[ReviewNote | None, AgentResult | None]:
    """Draft a check for the one note worth it, replay it once, and put what code saw on the note.

    ``approved`` is each approved check of this goal as (id, description, check); ``replay`` runs one check
    on the delivered code and gives its result, or None when it could not start.

    The note comes back changed in place: ``check`` always; ``backed`` with the evidence when the browser
    refuted the check; one level lower with ``lowered`` when the check passed. (the note, the Checker's
    run), or (None, None) when no note is worth a check or nothing is left of the budget.
    """
    note = candidate(notes)
    if note is None or (budget is not None and budget.exhausted()):
        return None, None
    checks = [check for _id, _description, check in approved]
    texts = [goal, note.goal_says, *[description for _id, description, _check in approved]]
    spec = AgentSpec(
        name="checker",
        system_prompt=checker_prompt(),
        output_schema=Drafted,
        max_steps=max_steps,
        timeout=_TIMEOUT,
        hand_in_at_tokens=CHECKER_HAND_IN_TOKENS,
        # Told while a step is left; asked again below, because a last step's answer is taken as it is.
        check=lambda answer: refusal(answer.check, checks, texts)[1] if isinstance(answer, Drafted) and answer.check is not None else "",
    )
    ran = await run_agent(spec, model, project_tools(project_dir), _task(note, goal, approved), run_dir=run_dir, secrets=list(secrets), budget=budget)
    drafted = ran.output if isinstance(ran.output, Drafted) else None
    if drafted is None:
        # No answer that was taken: the last one handed in is still read, so what is said is why it was refused.
        handed_in = _last_check(ran)
        why = refusal(handed_in, checks, texts)[1] if handed_in is not None else ""
        note.check = ReviewCheck(quote=note.goal_says, status="refused", said=why or f"the Checker handed in no check ({ran.error or ran.status})")
        return note, ran
    check, why = refusal(drafted.check, checks, texts)
    if check is None:
        said = " ".join(drafted.why_not.split())[:MAX_WHY_CHARS] if drafted.check is None and drafted.why_not.strip() else why
        note.check = ReviewCheck(quote=note.goal_says, status="refused", said=said)
        return note, ran
    status, said = verdict(await replay(check))
    note.check = ReviewCheck(quote=note.goal_says, check=check.model_dump(mode="json", exclude_none=True), status=status, said=said)
    if status == "refuted":
        note.backed, note.evidence = True, said
    elif status == "passed":
        note.severity, note.lowered = "medium", ANSWERED
    return note, ran


ANSWERED = "handed in as high, and answered by a check that passed: a browser check drafted from the note held on the delivered code"
FIXED = "answered by a check that passed after the repair: the browser refuted it before, and it holds now"


def _last_check(ran: AgentResult) -> Any:
    """The ``check`` of the last answer handed in, by a run that ended without one being taken; None when there is none."""
    for message in reversed(ran.messages):
        for call in reversed(getattr(message, "tool_calls", None) or []):
            if call.get("name") == "submit" and isinstance(call.get("args"), dict):
                return call["args"].get("check")
    return None


async def replay_again(note: ReviewNote, replay: Replay) -> ReviewNote:
    """After the one repair: the same check, as it was replayed before it. The note to report.

    It holds now: the note is answered (``fixed``), one level lower, and asks for nothing. Refuted again:
    ``still_refuted``, and it stays a fact. It could not be run: the repair's code was not read by it, the
    note is a model's word again, and that is said.
    """
    kept = note.check
    assert kept is not None
    try:
        check = Check.model_validate(kept.check)
    except ValueError:
        return note
    status, said = verdict(await replay(check))
    if status == "passed":
        return note.model_copy(
            update={"backed": False, "evidence": "", "severity": "medium", "lowered": FIXED, "check": kept.model_copy(update={"status": "fixed", "said": ""})}
        )
    if status == "refuted":
        return note.model_copy(update={"backed": True, "evidence": said, "check": kept.model_copy(update={"status": "still_refuted", "said": said})})
    return note.model_copy(update={"backed": False, "evidence": "", "check": kept.model_copy(update={"status": "not_run", "said": said})})


def refuted_note(notes: Sequence[ReviewNote]) -> ReviewNote | None:
    """The note whose check the browser refuted on the code that is handed over, if there is one."""
    return next((n for n in notes if n.check is not None and n.check.status in REFUTED and n.backed), None)


def refuted_line(notes: Sequence[ReviewNote]) -> str:
    """What the end of a run says when a check drafted from the review was refuted; '' when none was.

    It says what the browser saw, which sentence of the goal that is about, and what the failure rests on: a
    check a model wrote and nobody approved. The check is in the sentence, so one look is enough to judge it.
    """
    note = refuted_note(notes)
    if note is None or note.check is None:
        return ""
    kept = note.check
    again = " again, after one repair" if kept.status == "still_refuted" else ""
    return (
        f"The browser refuted a sentence of the goal{again}: «{kept.quote}». This rests on a check a model drafted from the "
        f"review's note and nobody approved, replayed on the delivered code ({kept.shown()}); {kept.said}. "
        f"Read the check before you trust this ending: it is in {FILE} in the run folder, and it is not part of the contract."
    )


def repair_lines(note: ReviewNote) -> list[str]:
    """What the one repair is told of a note that stands on a refuted check: the sentence, the check, what was seen."""
    kept = note.check
    assert kept is not None
    return [
        "   This point is a model's, from reading your change. With it came a browser check, drafted from this sentence "
        f'of the goal: "{kept.quote}"',
        "   A program replayed the check on your change, and the browser did not see what it expects. Nobody approved "
        "this check; it is replayed again after your turn, as it is here. Fix the code so the sentence holds:",
        untrusted("check", "\n".join(kept.lines())),
        f"   What the browser saw: {kept.said}",
    ]


def record(note: ReviewNote) -> dict[str, Any]:
    """What is kept in the run folder (``FILE``): the note, the sentence, the check, and what became of it."""
    kept = note.check
    assert kept is not None
    return {
        "sentence": kept.quote,
        "note": {"file": note.file, "line": note.line, "explanation": note.explanation, "case": note.case},
        "check": kept.check,
        "status": kept.status,
        "said": kept.said,
        "drafted_by": "a model (the Checker), from the review's note",
        "approved_by": None,
    }


def _task(note: ReviewNote, goal: str, approved: Sequence[tuple[str, str, Check]]) -> str:
    where = f"{note.file}:{note.line}" if note.file and note.line else note.file
    parts = [
        "## What the change is for",
        goal.strip() or "(not stated)",
        "",
        "## The sentence of the goal the note is about",
        f'"{note.goal_says[: proofs.MAX_QUOTE_SHOWN]}"',
        "",
        "## The note (a model wrote it from reading the change)",
        f"`{where or 'the change'}`: {note.explanation}",
    ]
    if note.case:
        parts.append(f"Its case: {note.case}")
    if note.quote:
        parts += [f"The line it quotes{' (the change removed it)' if note.quote_removed else ''}:", untrusted("code", note.quote)]
    parts += ["", "## The approved checks (each passed in the browser; their targets are the only ones you may use)"]
    for check_id, description, check in list(approved)[:MAX_SHOWN_CHECKS]:
        parts += [f"### {check_id}: {description}", untrusted("check", json.dumps(check.model_dump(mode='json', exclude_none=True)))]
    parts += ["", "Write the one check and hand it in, or hand in none."]
    return "\n".join(parts)
