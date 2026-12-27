"""The end of a run that needs a person is a few lines, and the whole reason is in the report (#492).

Seen live on 2026-12-27: a run ended "Needs human" with 45 lines of running text in a terminal of 110 columns. Five
checks were in doubt for one reason, which was written out per check, three earlier checks failed before the change,
three more could not be judged and were named three times, and the one thing to do stood in it twice. All of it was
true, and nobody would have read it.

The outcome of the first tests has the shape of that run, with other names. Its reason is put together by the same
functions as in ``graph/nodes.py: finalize``; the last test lets a run do it, with replays answered from a table.
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

from contexer.checkpoint.outside import outside_line
from contexer.cli import run_cli, term
from contexer.cli.ending import LONG, Ending, shortened
from contexer.contract import Contract, ContractStore
from contexer.controller import RunOutcome, RunSettings
from contexer.crew.checkfacts import FactKind, check_facts, in_short, suspected
from contexer.gate.models import AsFound, ContractOutcome, GateDecision, RunResult
from contexer.graph import GraphController
from contexer.graph.doubt import doubted_labels, only_doubted, rule_doubt_line, what_to_do
from contexer.verification.checks import UNTOLD, Check, CheckResult, ExpectationOutcome
from contexer.verification.models import AcceptanceCriterion, CriterionResult, VerificationResult
from tests.loop_helpers import GOOD_JS, RecordingAgent, Replays, copy_todo, fast_runner

SHOP = "stock-page-app-stock-let-me-save"
SIGN_IN = "sign-in-page-pressing-enter-empty"
ORDERS = "orders-page-signed-in-app-orders"
IN_DOUBT = {
    "save-shows-n-left": "Saving 20 for Blue mug makes its row show 20 boxes left.",
    "running-low-at-seven": "Saving 7 for Tea towel shows 7 boxes left and a Running low badge in its row.",
    "no-running-low-at-eight": "Saving 8 for Tea towel shows 8 boxes left and no Running low badge in its row.",
    "each-item-own-count": "Saving 3 for Blue mug and 9 for Tea towel keeps each row's own count and badge.",
    "count-kept-after-reload": "A saved count of 5 for Tea towel is still shown as 5 left with Running low after reloading the page.",
}
STALE = {
    "orders-last-week-zero": "The Orders page shows the zero-state summary when nothing was ordered in the last 7 days.",
    "orders-last-week-singular": "Placing one order updates the summary to the singular message without a reload.",
    "orders-last-week-updates-after": "Deleting an order updates the summary without a reload.",
}
NOT_JUDGED = {
    f"{SIGN_IN}/empty-name-shows-message": "Submitting sign-in with an empty name shows the empty-name message.",
    f"{SIGN_IN}/right-name-shows-neither": "Submitting sign-in with a right name shows neither message.",
    f"{ORDERS}/orders-last-week-plural": "Placing more than one order updates the summary to the plural message.",
}
TRACE_STORE = ".devserver/state/v3/trace-store/" + "a590acd7" * 8 + ".sqlite"
SAW = "Could not perform step 2 'click button \"Sign in\"' (Locator.click: Timeout 7500ms exceeded.); no button \"Sign in\" on the page"
STEPS = [{"action": "goto", "value": "/app/stock"}]
CHECK = {"steps": STEPS, "expect": [{"kind": "visible", "target": {"text": "20 left"}}]}


def _replayed(cid: str, checks: dict[str, str], *, not_told: bool = False) -> ContractOutcome:
    """A contract whose checks all failed; ``not_told``: because the page does not tell which item each one means."""
    criteria = [AcceptanceCriterion(id=key, description=said, check=Check.model_validate(CHECK)) for key, said in checks.items()]
    rows = [
        CriterionResult(
            criterion_id=key, description=said, passed=False, evidence="seen", method="assertion",
            check_result=CheckResult(
                criterion_id=key, passed=False,
                outcomes=[ExpectationOutcome(description=f'text "{n} left" in listitem "Item {n}" is visible', passed=False, actual="<none>", not_told=not_told)],
            ),
        )
        for n, (key, said) in enumerate(checks.items(), 1)
    ]  # fmt: skip
    return ContractOutcome(contract=Contract(id=cid, goal="g", criteria=criteria), verification=VerificationResult(passed=False, criteria_results=rows))


def _outcome(
    folder: Path,
    *,
    in_doubt: dict[str, str] | None = None,
    stale: dict[str, str] | None = None,
    not_judged: dict[str, str] | None = None,
    outside: list[str] | None = None,
    begins: str = "Stopped after attempt 1, with no further coding turn:",
    ends: str = "",
    report: bool = True,
) -> RunOutcome:
    """A run that ends for a person, with its reason put together as ``finalize`` does it."""
    contracts = [_replayed(SHOP, in_doubt, not_told=True)] if in_doubt else []
    contracts += [_replayed(ORDERS, stale)] if stale else []
    for label, said in (not_judged or {}).items():
        contracts.append(_replayed(label.split("/")[0], {label.split("/")[1]: said}))
    decision = GateDecision(
        outcome="fail", stale=[f"{ORDERS}/{key}" for key in stale or {}], not_judged=list(not_judged or {}),
        fails_as_found={label: AsFound(here=SAW, there=SAW) for label in not_judged or {}},
        fails_as_found_why=f"[app] reset ran before each check; {TRACE_STORE} changed during a coding turn",
    )  # fmt: skip
    final = RunResult(run_id="r", project_dir=".", started_at="", contracts=contracts, decision=decision)
    doubted = doubted_labels(final)
    reason = f"{begins} {only_doubted(final)}".strip()
    for line in (decision.stale_line(), decision.not_judged_line(), outside_line(outside or [])):
        reason = f"{reason} {line}".strip()
    rule = rule_doubt_line({label: {"attempt": 1, "fact": fact} for label, fact in doubted.items()}, succeeded=False, reason=reason)
    if report:
        (folder / "report.html").write_text("<p>", encoding="utf-8")
    return RunOutcome(
        run_id="r", contract_id=SHOP, agent="scripted", terminal="needs_human", engine="graph", run_dir=str(folder),
        reason=" ".join(filter(None, [reason, rule, ends])), final=final, doubted_checks=doubted, stale=list(decision.stale),
        not_judged=list(decision.not_judged), not_judged_since=dict.fromkeys(decision.not_judged, "r"), outside_changes=outside or [],
    )  # fmt: skip


def _live(folder: Path, **more: Any) -> RunOutcome:
    return _outcome(folder, in_doubt=IN_DOUBT, stale=STALE, not_judged=NOT_JUDGED, outside=[TRACE_STORE], **more)


def _plain(folder: Path, reason: str, **said: Any) -> RunOutcome:
    (folder / "report.html").write_text("<p>", encoding="utf-8")
    final = RunResult(run_id="r", project_dir=".", started_at="", contracts=[], decision=GateDecision(outcome="fail"))
    fields: dict[str, Any] = {"terminal": "failed_checks", "engine": "graph", "run_dir": str(folder), "final": final, **said}
    return RunOutcome(run_id="r", contract_id=SHOP, agent="scripted", reason=reason, **fields)


def _screen(outcome: RunOutcome, monkeypatch: pytest.MonkeyPatch, width: int = 110) -> list[str]:
    """What the terminal shows, line by line. The run's folder is where the command was called, as in a project."""
    monkeypatch.chdir(outcome.run_dir)
    monkeypatch.setattr(term, "_encodable", lambda char: True)
    console = Console(record=True, width=width, force_terminal=False, color_system=None)
    run_cli._render(console, outcome)
    return [line.rstrip() for line in console.export_text().splitlines() if line.strip()]


def _short(outcome: RunOutcome) -> Ending:
    short = shortened(outcome)
    assert short is not None, outcome.reason
    return short


def _rows(short: Ending, key: str) -> list[str]:
    """The lines of ``key``: its own and those under it."""
    found: list[str] = []
    under = ""
    for name, value in short.rows:
        under = name if name.strip() else under
        if under == key:
            found.append(value)
    return found


# -- the run that was seen ----------------------------------------------------------------------------------------


def test_the_end_of_the_run_that_was_seen_is_at_most_15_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outcome = _live(tmp_path)
    assert len(outcome.reason) > 4000 and outcome.reason.count("approve it again") == 2  # the shape of the live one

    lines = _screen(outcome, monkeypatch)
    [report] = [n for n, line in enumerate(lines) if "report.html" in line]
    said = lines[: report + 1]
    text = " ".join(" ".join(said).split())

    assert len(said) <= 15, "\n".join(said)
    assert max(len(line) for line in lines) <= 110
    assert said[0].startswith("! Needs human · Stopped after attempt 1, with no further coding turn")
    # The doubt is said once, with its five checks under it by their titles.
    assert text.count("does not tell which item is meant") == 1
    assert "5 checks" in text and all(text.count(title[:60]) == 1 for title in IN_DOUBT.values())
    assert not any(key in text for key in IN_DOUBT)
    # The earlier checks are counted, the ones a person has to decide about first.
    assert text.count("3 checks passed before") == 1 and text.count("3 checks failed before") == 1
    # What to do is in it once.
    assert text.count("Correct the check in") == 1 and text.count(f"`contexer contract approve {SHOP}`") == 1
    # The evidence and the name of the file are left to the report, which is named once.
    assert "Timeout" not in text and "trace-store" not in text and "1 file" in text
    assert "the whole reason" in said[-1]


def test_the_reason_itself_stays_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outcome = _live(tmp_path)
    before = outcome.model_dump_json()
    _screen(outcome, monkeypatch)
    assert outcome.model_dump_json() == before


def test_with_no_report_to_read_the_reason_is_printed_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outcome = _live(tmp_path, report=False)
    text = " ".join(" ".join(_screen(outcome, monkeypatch, width=400)).split())
    assert outcome.reason in text and "the whole reason" not in text


def test_what_only_the_reason_says_is_still_said(tmp_path: Path) -> None:
    """The rows take the place of the texts made from the same fields, and of nothing else."""
    lacks = "The app's log names STOCK_API_URL, which is in .env and which the app was not given: `[app] pass_env` gives it."
    short = _short(_live(tmp_path, ends=lacks))
    assert short.said.startswith("Stopped after attempt 1, with no further coding turn:") and short.said.endswith(lacks)
    assert "[" + SHOP not in short.said and "earlier check" not in short.said


# -- each kind of row ---------------------------------------------------------------------------------------------


def test_one_check_in_doubt_is_said_in_the_singular(tmp_path: Path) -> None:
    short = _short(_outcome(tmp_path, in_doubt=dict(list(IN_DOUBT.items())[:1]), outside=[TRACE_STORE]))
    why, name = _rows(short, "In doubt")
    assert why.startswith("1 check: ") and name.endswith(IN_DOUBT["save-shows-n-left"])
    assert _rows(short, "Files") == ["1 file that no commit holds changed during a coding turn, and the checks may rest on it"]
    assert _rows(short, "Next") == [what_to_do([f"{SHOP}/save-shows-n-left"])]


def test_only_checks_that_failed_before_are_counted_and_nothing_is_asked(tmp_path: Path) -> None:
    many = {f"orders-{n}-{'x' * 20}": f"Order {n} is shown." for n in range(12)}
    begins = "Not all checks passed after 2 repair round(s). stock/save: expected text \"20 left\" is visible, got <no matching element>."
    short = _short(_outcome(tmp_path, stale=many, begins=begins))
    assert short.said == begins
    assert short.rows == [("Earlier", "12 checks failed before this change too, and are not proven")]


def test_a_check_nobody_could_judge_is_named_for_the_person_who_decides(tmp_path: Path) -> None:
    one = dict(list(NOT_JUDGED.items())[:1])
    outcome = _outcome(tmp_path, not_judged=one, begins="Every other check proven in the browser (attempt 1).")
    short = _short(outcome)
    assert short.said == "Every other check proven in the browser (attempt 1)."
    why, name = _rows(short, "Earlier")
    assert why == "1 check passed before and now fails on the old code too: a person has to decide"
    assert name.endswith("Submitting sign-in with an empty name shows the empty-name message.")

    # With no replay before the run nothing says that it passed then.
    never = f"The earlier checks were not replayed: {'the app did not answer, ' * 20}so nothing is known."
    decision = GateDecision(outcome="fail", not_judged=list(one), not_judged_why=never)
    assert outcome.final is not None
    unknown = outcome.model_copy(
        update={
            "final": outcome.final.model_copy(update={"decision": decision}),
            "not_judged_since": {},
            "reason": f"Not all checks passed. {decision.not_judged_line()}",
        }
    )
    short = _short(unknown)
    assert short.said == "Not all checks passed."
    assert _rows(short, "Earlier")[0] == "1 check fails, and nobody knows whether it passed before: it was not replayed then"


def test_checks_doubted_for_different_reasons_stand_under_their_own(tmp_path: Path) -> None:
    outcome = _live(tmp_path)
    first, second, third, *_ = outcome.doubted_checks
    held = suspected([], CheckResult(criterion_id="c", passed=False, outcomes=[_seen(held_before=True)]))
    assert held is not None
    outcome.doubted_checks = {first: outcome.doubted_checks[first], second: held.line, third: "a fact of a version to come [bold]that has no short words"}
    lines = _rows(_short(outcome), "In doubt")
    assert [line.startswith("1 check: ") for line in lines] == [True, False] * 3
    assert lines[2] == f"1 check: {in_short(held.line)}"
    assert "a fact of a version to come \\[bold]that has no short words" in lines[4]


def test_of_many_checks_the_first_are_named_and_the_rest_counted(tmp_path: Path) -> None:
    short = _short(_outcome(tmp_path, in_doubt={f"c{n}": f"Row {n} is shown." for n in range(9)}, not_judged=NOT_JUDGED))
    why, *names = _rows(short, "In doubt")
    assert why.startswith("9 checks: ") and len(names) == 6 and "4 more" in names[-1] and "Row 4 is shown." in names[4]
    assert len(_rows(short, "Earlier")) == 1  # counted: the names went to the checks that have something to do


def test_a_check_of_a_contract_that_is_not_in_the_result_goes_by_its_own_id(tmp_path: Path) -> None:
    outcome = _live(tmp_path)
    outcome.final = None
    short = _short(outcome)
    names = _rows(short, "In doubt")[1:]
    assert [name.split()[-1] for name in names] == list(IN_DOUBT)
    # Nothing could be taken out of the reason, so its first sentence stands for it and no row says a thing twice.
    assert short.said.endswith("the check may be one no correct page can pass, or the app did not do it.")


def test_a_title_is_one_line_of_plain_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    title = "Saving [red]20[/] makes\nits row \x1b[2J\u202eshow " + "20 boxes left " * 12
    outcome = _outcome(tmp_path, in_doubt={"save": title}, outside=[TRACE_STORE])
    lines = _screen(outcome, monkeypatch)
    [name] = [line for line in lines if "Saving" in line]
    assert "Saving [red]20[/] makes its row" in name and name.endswith("…") and len(name) <= 110
    assert not any(char in "\n".join(lines) for char in ("\x1b", "\u202e"))


def test_changed_rules_are_not_answered_with_correct_the_check(tmp_path: Path) -> None:
    outcome = _live(tmp_path)
    outcome.terminal, outcome.reason = "tampered", "Files that define done were changed while the app ran and were put back: " + "a/b.json, " * 80
    short = _short(outcome)
    assert short.rows == [] and short.said.startswith("Files that define done were changed") and len(short.said) <= LONG


# -- a reason with no field behind it, and those that stay as they are --------------------------------------------


def test_a_long_reason_with_no_field_is_cut_after_a_sentence_and_the_report_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sentence = "The app did not start on port 5173, and its log says that [vite] could not read its own settings. "
    outcome = _plain(tmp_path, sentence * 12)
    short = _short(outcome)
    assert short.rows == [] and short.said == (sentence * 5).strip() and len(short.said) <= LONG
    text = " ".join(" ".join(_screen(outcome, monkeypatch)).split())
    assert text.count(sentence.strip()) == 5 and "report.html (the whole reason" in text


def test_a_run_that_replayed_nothing_says_to_its_end_what_to_do(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The goal is about nothing a browser shows, the app does not start, the reset does not work: such a run stops before the
    coding agent is paid, and the last sentences say so and what to do. A cut took exactly those away."""
    ends = "Nothing was built and nothing was spent on the coding agent. State the goal as something visible in the app."
    outcome = _plain(tmp_path, "This goal is about something a browser check cannot observe: " + "the keys are rotated, " * 30 + ends, terminal="needs_human", final=None)
    assert len(outcome.reason) > LONG and shortened(outcome) is None
    assert ends in " ".join(" ".join(_screen(outcome, monkeypatch)).split())


def test_a_sentence_that_is_too_long_is_cut_at_a_word_and_says_so(tmp_path: Path) -> None:
    """What fails is in the second sentence: a cut after the first would show nothing of it."""
    outcome = _plain(tmp_path, "Not all checks passed after 2 repair round(s). stock/save-shows-n-left: expected " + "one more word " * 60)
    said = _short(outcome).said
    assert "stock/save-shows-n-left" in said and said.endswith("…") and LONG - 20 < len(said) <= LONG
    assert outcome.reason.startswith(f"{said[:-1]} ")


def test_one_plain_failure_reads_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reason = (
        'Not all checks passed after 2 repair round(s) (attempt 2, the best one). stock/save-shows-n-left: expected text "20 left" is '
        'visible, got <no matching element>; no text "20 left" on the page; closest: a heading "Stock", a button "Save".'
    )
    outcome = _plain(tmp_path, reason, stale=["orders/zero"])
    assert shortened(outcome) is None
    lines = _screen(outcome, monkeypatch, width=400)
    assert lines[0] == f"✗ Failed checks · {reason}" and lines[1].split() == ["Report", "report.html"]


@pytest.mark.parametrize("terminal", ["succeeded", "cancelled", "internal_error"])
def test_a_success_and_a_run_that_was_cut_short_read_as_before(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, terminal: str) -> None:
    """A run that was stopped or broke ends on the command that goes on with it: that is not left to the report."""
    reason = "Every check proven in the browser. " + "The project's lint did not finish. " * 30 + "`contexer run --resume r` continues it."
    outcome = _plain(tmp_path, reason, terminal=terminal)
    assert shortened(outcome) is None
    assert reason in " ".join(" ".join(_screen(outcome, monkeypatch, width=3000)).split())


# -- the words for each kind of doubt -----------------------------------------------------------------------------


def _seen(actual: str = "", **said: Any) -> ExpectationOutcome:
    return ExpectationOutcome(description='button "Save" is hidden or absent', passed=False, actual=actual, **said)


def _step_facts() -> dict[FactKind, str]:
    """The four facts that are read from the checks alone, each from a check that has it."""
    def add(name: str) -> list[dict[str, Any]]:
        return [{"action": "fill", "target": {"placeholder": "Add"}, "value": name}, {"action": "click", "target": {"role": "button", "name": "Add"}}]

    row = {"role": "listitem", "name": "q7 alpha"}
    only = {"action": "check", "target": {"role": "checkbox", "name": "Starred only"}}
    star = {"action": "click", "target": {"role": "button", "name": "Star", "within": row}}
    checks = {
        "hidden": {"steps": [*add("q7 alpha"), only, star], "expect": [{"kind": "visible", "target": row}]},
        "gone": {"steps": [*add("q7 alpha"), only], "expect": [{"kind": "hidden", "target": row}]},
        "stays": {"steps": [*add("q7 alpha"), only], "expect": [{"kind": "visible", "target": row}]},
        "own": {
            "steps": add("Starred q7 alpha"),
            "expect": [{"kind": "count", "target": {"text": "Starred"}, "max": 0, "within": {"role": "listitem", "name": "Starred q7 alpha"}}],
        },
    }
    made = {key: Check.model_validate(check) for key, check in checks.items()}
    return {fact.kind: fact.line for key, check in made.items() for fact in check_facts(key, check, made, goal="star a task")}


def test_every_fact_has_short_words_of_its_own() -> None:
    facts: dict[str, str] = dict(_step_facts())
    results = {
        "held_before": CheckResult(criterion_id="c", passed=False, outcomes=[_seen(held_before=True)]),
        "never_said": CheckResult(criterion_id="c", passed=False, outcomes=[_seen()], page_said_as_found=True),
        "not_told": CheckResult(criterion_id="c", passed=False, outcomes=[_seen("two of them", not_told=True)]),
        **{why: CheckResult(criterion_id="c", passed=False, outcomes=[_seen(f"the same: {why}", not_told=True)]) for why in UNTOLD},
    }
    for name, result in results.items():
        fact = suspected([], result)
        assert fact is not None, name
        facts[name] = fact.line
    assert {"hidden_by_only", "sibling_hidden", "contradicts", "own_name"} <= facts.keys()

    short = {name: in_short(line) for name, line in facts.items()}
    assert all(short.values()), short
    assert all(len(line) <= 90 and not line.endswith(".") for line in short.values()), short
    assert len(set(short.values())) == len(short) - 1  # two checks that no page meets both: one thing to say
    assert short["sibling_hidden"] == short["contradicts"]
    assert in_short("a fact of a version to come") == ""


# -- a run ends on it ---------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_run_that_ends_on_doubted_checks_leaves_nothing_of_them_in_its_first_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The rows stand for texts ``finalize`` put into the reason: when it says them in other words, this fails."""
    project = copy_todo(tmp_path)
    store = ContractStore(project)
    whole = store.load("todo-basics")
    made, earlier = (
        whole.model_copy(update={"id": cid, "goal": goal, "criteria": criteria, "approval": None}).approved_by("tester")
        for cid, goal, criteria in (("show", "Show the tasks", whole.criteria[:2]), ("before", "Delete a task", whole.criteria[2:4]))
    )
    store.remove("todo-basics")
    for each in (made, earlier):
        store.save(each)
    replays = Replays(monkeypatch)
    replays.failing = {f"{c.id}/{k.id}" for c in (made, earlier) for k in c.criteria}
    rows = replays._rows

    def not_told(contract: Contract) -> list[CriterionResult]:
        found = rows(contract)
        for n, row in enumerate(found if contract.id == "show" else []):
            assert row.check_result is not None
            row.check_result.outcomes = [ExpectationOutcome(description=f'text "{n} left" is visible', passed=False, actual="<none>", not_told=True)]
        return found

    monkeypatch.setattr(replays, "_rows", not_told)
    agent = RecordingAgent([{"app.js": GOOD_JS + "\n// built\n"}])
    outcome = await GraphController(project, agent, RunSettings(), runner=fast_runner()).run(made, [earlier])

    assert outcome.terminal == "needs_human" and len(outcome.doubted_checks) == 2 and len(outcome.stale) == 2, outcome.reason
    short = _short(outcome)
    assert short.said == "Stopped after attempt 1, with no further coding turn: what is left to repair is in doubt."
    assert [key for key, _ in short.rows] == ["In doubt", " ", " ", "Earlier", "Next"]
    assert outcome.reason in html.unescape((Path(outcome.run_dir) / "report.html").read_text(encoding="utf-8"))
