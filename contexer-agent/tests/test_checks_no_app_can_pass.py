"""``--yes`` pays for no coding turn on checks that Contexer itself says no correct app can pass (#317).

Two kinds of finding were one: "no correct app passes this" and "this may prove too little" were both a flag, and
``--yes`` read neither. The first kind now stops ``--yes`` before any coding turn: two checks that say the opposite of
the same steps, or one that expects a change and does nothing (#607, ``test_changed_where_nothing_is_done.py``). What any other
rule says of one check is not of that kind, because an app that is right was stopped by each of them, and neither are two checks that time can make true one after the other: only what the steps made themselves, an
element with the name that was typed, is there or it is not.
"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import run_cli
from contexer.cli.run_approval import no_app_passes
from contexer.contract import Contract, ContractStore
from contexer.contract.filters import CANNOT_BOTH, OPPOSITE
from contexer.contract.kinds import cannot_pass, in_short
from contexer.contract.lint import approval_flags, contract_gaps, flagged_lines
from contexer.contract.store import AUTOMATIC_APPROVAL
from contexer.github.issues import draft_comment
from tests.fakes import AgentScript, submit
from tests.loop_helpers import COUNT_BUG_JS, GOOD_JS, Replays, copy_todo

GOAL = "A todo list: tasks can be added and deleted"
FIELD = {"placeholder": "What needs doing?"}
MILK = {"role": "listitem", "name": "Buy oat milk"}


def _add(name: str) -> list[dict[str, Any]]:
    return [{"action": "fill", "target": FIELD, "value": name}, {"action": "click", "target": {"role": "button", "name": "Add"}}]


def _press(name: str, within: dict[str, Any] | None = None, role: str = "button") -> dict[str, Any]:
    return {"action": "click", "target": {"role": role, "name": name, **({"within": within} if within else {})}}


def _sees(target: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "visible", "target": target}


def _gone(target: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "hidden", "target": target}


# After the same steps one expects the task gone, and the other presses a button in it. Neither has a flag of its own.
NOT_LISTED = {"steps": _add("Buy oat milk"), "expect": [_gone(MILK), _sees({"text": "1 left"})]}
DELETES = {"steps": [*_add("Buy oat milk"), _press("Delete", MILK)], "expect": [_sees({"text": "0 left"})]}
CONTRADICT = {"not-listed": NOT_LISTED, "deletes": DELETES}
# It reads back what it typed: it proves nothing, and every app passes it.
READS_BACK = {"steps": [{"action": "fill", "target": FIELD, "value": "Buy oat milk"}], "expect": [{"kind": "value", "target": FIELD, "equals": "Buy oat milk"}]}


def _contract(raw: dict[str, dict[str, Any]], goal: str = GOAL) -> Contract:
    criteria = [{"id": name, "description": f"What {name} says", "check": check} for name, check in raw.items()]
    return Contract.model_validate({"id": "drafted", "goal": goal, "criteria": criteria, "source": "llm"})


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in ("CONTEXER_ENGINE", "VISUAL", "EDITOR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    copied = copy_todo(tmp_path)
    for file in (copied / ".contexer" / "contracts").iterdir():
        file.unlink()
    (copied / "app.js").write_text(COUNT_BUG_JS, encoding="utf-8", newline="")
    return copied


@pytest.fixture
def terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)


def _run(project: Path, *args: str, input: str | None = None) -> Any:
    turns = project.parent / "turns.json"
    turns.write_text(json.dumps([{"app.js": GOOD_JS}]), encoding="utf-8")
    return CliRunner().invoke(
        cli,
        ["run", "--dir", str(project), "--agent", "scripted", "--model", str(turns), "--attempts", "1", "--no-review", "--no-plan", *args],
        input=input,
        env={"COLUMNS": "400"},
    )


def _drafter(monkeypatch: pytest.MonkeyPatch, raw: dict[str, dict[str, Any]]) -> AgentScript:
    """A model that drafts these checks, and returns the same ones when it is told what is wrong with them."""
    checks = [{"id": name, "description": f"What {name} says", "check": check} for name, check in raw.items()]
    model = AgentScript(intent=[submit(behaviours=["Tasks can be added"], checks=checks), submit(checks=checks)])
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: model)
    return model


def _coded(project: Path) -> bool:
    """Whether the coding agent took a turn: all it does is to write the file."""
    return (project / "app.js").read_text(encoding="utf-8") == GOOD_JS


def _only(project: Path) -> Contract:
    [stored] = ContractStore(project).list()
    return stored


def _record(project: Path) -> dict[str, Any]:
    [run] = [p / "run.json" for p in (project / ".contexer" / "runs").iterdir() if (p / "run.json").is_file()]
    return json.loads(run.read_text(encoding="utf-8"))


def _record_of(result: Any, project: Path) -> dict[str, Any]:
    """The record of the one run ``result`` is of; with what was printed when there is none."""
    assert (project / ".contexer" / "runs").is_dir(), result.output
    return _record(project)


# -- a run ---------------------------------------------------------------------------------------------------------


def test_yes_stops_before_the_coding_turn_when_the_drafter_repeats_two_checks_that_cannot_both_pass(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _drafter(monkeypatch, CONTRADICT)
    result = _run(project, GOAL, "--yes")
    out = _plain(result.output)

    assert len(model.seen["intent"]) == 2, out  # the draft, and the one round that is sent back
    assert result.exit_code == 2, out
    assert not _coded(project)
    stored = _only(project)
    assert stored.status == "draft" and [c.id for c in stored.criteria] == ["not-listed", "deletes"]
    said = out[out.index("Not approved") :]
    assert "[not-listed]" in said and "[deletes]" in said and "no correct app can pass" in said
    path = _plain(str(ContractStore(project).path_for(stored.id)))
    assert path in said and f"contexer contract approve {stored.id}" in said and f"contexer run --contract {stored.id}" in said
    assert "--approve-anyway" in said


def test_the_override_goes_on_records_the_flags_and_the_end_names_the_checks(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _drafter(monkeypatch, CONTRADICT)
    Replays(monkeypatch).nothing_works = True
    result = _run(project, GOAL, "--yes", "--approve-anyway")
    out = _plain(result.output)

    assert result.exit_code == 1, out
    stored, run = _only(project), _record(project)
    assert len(run["attempts"]) == 1
    assert stored.approval is not None and stored.approval.by == AUTOMATIC_APPROVAL
    assert any("[not-listed] and [deletes] cannot both pass" in flag for flag in run["approved_flags"])
    end = out[out.index("Failed checks") :]
    assert "no correct app can pass [not-listed] and [deletes]" in end
    report = _plain((Path(run["run_dir"]) / "report.html").read_text(encoding="utf-8"))
    assert "no correct app can pass [not-listed] and [deletes]" in report and "cannot both pass" in report


def test_a_flag_that_a_check_may_prove_too_little_does_not_stop_yes(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _drafter(monkeypatch, {"reads-back": READS_BACK})
    Replays(monkeypatch).nothing_works = True
    result = _run(project, GOAL, "--yes")
    out = _plain(result.output)
    run = _record(project)
    assert len(run["attempts"]) == 1 and run["approved_flags"], out
    # The end names it too, and says nothing that is not so.
    end = out[out.index("Failed checks") :]
    assert "[reads-back]" in end and "no correct app" not in end


def test_the_prompt_warns_when_all_there_is_to_say_is_that_two_checks_cannot_both_pass(
    project: Path, monkeypatch: pytest.MonkeyPatch, terminal: None
) -> None:
    _drafter(monkeypatch, CONTRADICT)
    result = _run(project, GOAL, input="n\n")
    out = _plain(result.output)
    warned = out[out.rindex("cannot both pass") : out.index("Approve these checks as the definition of done?")]
    assert "No correct app can pass [not-listed] and [deletes]" in warned and "may prove less" not in warned, out
    assert _only(project).status == "draft" and not _coded(project)


def test_the_prompt_counts_the_flags_about_the_checks_together(project: Path, terminal: None) -> None:
    """Two that expect the opposite of a message: both can pass, so --yes does not stop, and a person is told."""
    ContractStore(project).save(_contract({"says-saved": {"steps": _add("x"), "expect": [_sees({"text": "Saved"})]}, "saved-goes": {"steps": _add("x"), "expect": [_gone({"text": "Saved"}), _sees({"text": "1 left"})]}}))
    out = _plain(_run(project, "--contract", "drafted", input="n\n").output)
    warned = out[out.rindex("expect the opposite of each other") : out.index("Approve these checks as the definition of done?")]
    assert "1 flag above is about the checks together" in warned and "No correct app" not in warned, out


def test_a_person_at_the_prompt_may_approve_them_all_the_same(project: Path, monkeypatch: pytest.MonkeyPatch, terminal: None) -> None:
    _drafter(monkeypatch, CONTRADICT)
    Replays(monkeypatch).nothing_works = True
    result = _run(project, GOAL, input="y\n")
    assert len(_record(project)["attempts"]) == 1, result.output


def test_a_contract_that_is_still_a_draft_is_stopped_before_the_run(project: Path) -> None:
    store = ContractStore(project)
    store.save(_contract(CONTRADICT))
    result = _run(project, "--contract", "drafted", "--yes")
    out = _plain(result.output)
    assert result.exit_code == 2 and "[not-listed] and [deletes]" in out and "--approve-anyway" in out, out
    assert store.load("drafted").status == "draft" and not (project / ".contexer" / "runs").exists()
    # A person who approved it has read the flags: --yes has nothing to approve then.
    store.approve("drafted", by="ada")
    assert "Not approved" not in _plain(_run(project, "--contract", "drafted", "--yes").output)


def test_a_contract_that_only_yes_approved_is_stopped_before_the_run_too(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An earlier version approved it, and nobody has read it since."""
    store = ContractStore(project)
    store.save(_contract(CONTRADICT))
    store.approve("drafted", by=AUTOMATIC_APPROVAL)
    result = _run(project, "--contract", "drafted", "--yes")
    out = _plain(result.output)
    assert result.exit_code == 2 and "Not approved" in out and "[not-listed] and [deletes]" in out and "--approve-anyway" in out, out
    assert not _coded(project) and not (project / ".contexer" / "runs").exists()
    Replays(monkeypatch).nothing_works = True
    assert len(_record_of(_run(project, "--contract", "drafted", "--yes", "--approve-anyway"), project)["attempts"]) == 1


@pytest.mark.parametrize(("approved_by", "warned"), [(AUTOMATIC_APPROVAL, True), ("ada", False)], ids=["only --yes had", "a person had"])
def test_a_run_without_yes_says_what_only_yes_approved_before_it_pays(project: Path, monkeypatch: pytest.MonkeyPatch, approved_by: str, warned: bool) -> None:
    """It is asked for by name, so it goes on; nobody was told of these checks."""
    store = ContractStore(project)
    store.save(_contract(CONTRADICT))
    store.approve("drafted", by=approved_by)
    Replays(monkeypatch).nothing_works = True
    result = _run(project, "--contract", "drafted")
    out = _plain(result.output)
    assert len(_record_of(result, project)["attempts"]) == 1, out
    before = out.partition("Attempt 1")[0]
    assert before != out, out
    assert ("no correct app can pass [not-listed] and [deletes]" in before) is warned, out
    assert (_plain(str(store.path_for("drafted"))) in before) is warned, out


def test_the_last_event_of_a_run_has_the_flags_and_the_checks_that_cannot_both_pass(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ContractStore(project).save(_contract({**CONTRADICT, "reads-back": READS_BACK}))
    Replays(monkeypatch).nothing_works = True
    result = _run(project, "--contract", "drafted", "--yes", "--approve-anyway", "--json")
    end = json.loads(result.output.strip().splitlines()[-1])
    assert [one["checks"] for one in end["approved_cannot_pass"]] == [["not-listed", "deletes"]], end
    assert any(flag.startswith("[reads-back] ") for flag in end["approved_flags"]) and end["approved_flags"] == _record(project)["approved_flags"]


@pytest.mark.parametrize(
    ("failing", "said"),
    [
        ({"reads-back"}, "[reads-back] was flagged when the checks were approved"),
        ({"deletes"}, "[deletes] was flagged when the checks were approved"),
        ({"not-listed", "deletes"}, "no correct app can pass [not-listed] and [deletes] as they are written, as far as code can tell"),
        ({"plain"}, ""),
    ],
    ids=["another one failed", "one of the two passed", "both failed", "none that failed was flagged"],
)
def test_the_end_of_a_run_names_no_flagged_check_that_was_proven_in_it(project: Path, monkeypatch: pytest.MonkeyPatch, failing: set[str], said: str) -> None:
    """A rule can be wrong. A check that passed is no reason that the run did not succeed."""
    plain = {"steps": _add("Buy bread"), "expect": [_sees({"role": "listitem", "name": "Buy bread"}), _sees({"text": "1 left"})]}
    ContractStore(project).save(_contract({**CONTRADICT, "reads-back": READS_BACK, "plain": plain}))
    replays = Replays(monkeypatch)
    replays.failing = {f"drafted/{name}" for name in failing}
    result = _run(project, "--contract", "drafted", "--yes", "--approve-anyway")
    run = _record_of(result, project)
    assert run["terminal"] != "succeeded" and run["approved_flags"], result.output
    rows = [_plain(line).removeprefix("Flagged ") for line in result.output.splitlines() if _plain(line).startswith("Flagged ")]
    assert rows == ([said] if said else [])


def test_a_tool_that_reads_events_gets_the_reason_and_the_checks(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _drafter(monkeypatch, CONTRADICT)
    result = _run(project, GOAL, "--yes", "--json")
    end = json.loads(result.output.strip().splitlines()[-1])
    assert (end["event"], end["terminal"], end["exit_code"], end["attempts"]) == ("end", "needs_human", 2, 0)
    assert "[not-listed]" in end["reason"] and "[deletes]" in end["reason"] and "--approve-anyway" in end["reason"]


def test_checks_that_only_yes_approved_and_that_never_passed_are_drafted_again(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """What an earlier version approved: the next run of the goal took it as it was, and paid for it again."""
    store = ContractStore(project)
    store.save(_contract(CONTRADICT))
    store.approve("drafted", by=AUTOMATIC_APPROVAL)
    monkeypatch.setattr("contexer.cli.leftover.same_goal", lambda *_a, **_k: store.load("drafted"))
    model = _drafter(monkeypatch, CONTRADICT)
    result = _run(project, GOAL, "--yes")
    out = _plain(result.output)
    assert result.exit_code == 2 and not _coded(project) and len(model.seen["intent"]) == 2, out
    assert "drafted again" in out


@pytest.mark.parametrize(("approved_by", "more"), [(AUTOMATIC_APPROVAL, ("--approve-anyway",)), ("ada", ())], ids=["the override", "a person had approved them"])
def test_such_checks_are_built_as_they_are_where_somebody_said_so(
    project: Path, monkeypatch: pytest.MonkeyPatch, approved_by: str, more: tuple[str, ...]
) -> None:
    store = ContractStore(project)
    store.save(_contract(CONTRADICT))
    store.approve("drafted", by=approved_by)
    monkeypatch.setattr("contexer.cli.leftover.same_goal", lambda *_a, **_k: store.load("drafted"))
    model = _drafter(monkeypatch, CONTRADICT)
    Replays(monkeypatch).nothing_works = True
    result = _run(project, GOAL, "--yes", *more)
    assert "intent" not in model.seen and "drafted again" not in _plain(result.output), result.output
    assert _record_of(result, project)["contract_id"] == "drafted"


@pytest.mark.usefixtures("terminal")
def test_the_question_about_checks_of_an_earlier_run_says_that_no_app_passes_them(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = ContractStore(project)
    store.save(_contract(CONTRADICT))
    store.approve("drafted", by=AUTOMATIC_APPROVAL)
    monkeypatch.setattr("contexer.cli.leftover.same_goal", lambda *_a, **_k: store.load("drafted"))
    _drafter(monkeypatch, CONTRADICT)
    Replays(monkeypatch).nothing_works = True
    result = _run(project, GOAL, input="y\n")
    out = _plain(result.output)
    assert "No correct app can pass [not-listed] and [deletes]" in out.partition("Build against these checks?")[0] != out, out
    assert _record_of(result, project)["contract_id"] == "drafted"  # a person said yes to that


@pytest.mark.parametrize(
    ("approved_by", "anyway", "approved"),
    [(AUTOMATIC_APPROVAL, False, False), (AUTOMATIC_APPROVAL, True, True), ("ada", False, True)],
    ids=["only --yes had", "only --yes had, and the override", "a person had"],
)
def test_a_resume_that_asks_again_stops_only_where_no_person_approved(tmp_path: Path, approved_by: str, anyway: bool, approved: bool) -> None:
    """``--resume RUN --pr --yes`` hands off what was built against these checks (``graph/engine.py: _approve_again``)."""
    contract = _contract(CONTRADICT)
    request = {
        "kind": "approve", "again": True, "approved_by": approved_by, "contract_id": contract.id,
        "checks": flagged_lines(contract), "flagged": in_short(contract).model_dump(),
    }  # fmt: skip
    out = io.StringIO()
    activity = type("Activity", (), {"stop": lambda self: None})()
    answer = run_cli._asker(Console(file=out, width=400, color_system=None), activity, True, ContractStore(tmp_path), anyway=anyway)(request)
    assert answer["approve"] is approved
    assert ("Not approved" in out.getvalue()) is not approved
    if not approved:  # what the run says of it: it was built, and is not handed off
        assert "[not-listed] and [deletes]" in answer["why"] and "--approve-anyway" in answer["why"] and "nothing was built" not in answer["why"]


@pytest.mark.parametrize(
    ("raw", "stored", "number", "approved"),
    [(CONTRADICT, True, 1, False), (CONTRADICT, True, 0, False), ({"reads-back": READS_BACK}, True, 1, True), (CONTRADICT, False, 1, True)],
    ids=["two that contradict", "two that contradict, not counted", "a flag of the other kind", "no contract of that name"],
)
def test_a_question_that_an_older_version_left_open_is_read_from_its_contract(
    tmp_path: Path, raw: dict[str, dict[str, Any]], stored: bool, number: int, approved: bool
) -> None:
    """``--resume RUN --yes`` answers it. It said how many are flagged, and not which kind. A pair was not in that number."""
    contract, store = _contract(raw), ContractStore(tmp_path)
    if stored:
        store.save(contract)
    out = io.StringIO()
    activity = type("Activity", (), {"stop": lambda self: None})()
    request = {"kind": "approve", "contract_id": contract.id, "checks": flagged_lines(contract), "flagged": number}
    answer = run_cli._asker(Console(file=out, width=400, color_system=None), activity, True, store)(request)
    assert answer["approve"] is approved, out.getvalue()
    if not approved:
        assert "[not-listed] and [deletes]" in answer["why"] and "nothing was built" in answer["why"]


def test_the_override_without_yes_is_refused(project: Path) -> None:
    result = _run(project, GOAL, "--approve-anyway")
    assert result.exit_code == 2 and "--approve-anyway goes with --yes" in _plain(result.output)


# -- which finding is of which kind ---------------------------------------------------------------------------------

PUBLISH = {"role": "button", "name": "Publish"}
SAVED = [_press("Save")]
ALPHA = {"role": "listitem", "name": "q7 alpha"}
BETA = {"role": "listitem", "name": "q7 beta"}


def _pair(one: list[dict[str, Any]], other: list[dict[str, Any]], *expect: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Two checks, "one" and "other", with these steps and one expectation each."""
    first, second = expect
    return {"one": {"steps": one, "expect": [first]}, "other": {"steps": other, "expect": [second]}}


def _none(target: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "count", "target": target, "max": 0}


PAID = {"role": "checkbox", "name": "Paid"}
STARRED_ONLY = [*_add("q7 alpha"), _press("Starred only", role="checkbox")]


def _tick(box: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"action": "click", "target": box}]


TICKED = _tick(PAID)


@pytest.mark.parametrize(
    "raw",
    [
        CONTRADICT,
        _pair(STARRED_ONLY, [*STARRED_ONLY, _press("Star", ALPHA)], _gone(ALPHA), _sees(ALPHA)),
        _pair(STARRED_ONLY, [*STARRED_ONLY, _press("q7 alpha", role="listitem")], _gone(ALPHA), _sees(ALPHA)),
        # An app that takes back what its server refuses passes both of these. Code cannot tell them from the pair above.
        _pair(_add("q7 alpha"), _add("q7 alpha"), _sees(ALPHA), _gone(ALPHA)),
        _pair(_add("q7 alpha"), _add("q7 alpha"), _none(ALPHA), _sees(ALPHA)),
        _pair(_add("Q7 Alpha"), _add("Q7 Alpha"), _sees(ALPHA), _gone(ALPHA)),
    ],
    ids=["acts in what is gone", "acts in what is hidden", "presses what is hidden", "there and gone", "none and one", "a capital letter"],
)
def test_no_correct_app_can_pass_both_of_these(raw: dict[str, Any]) -> None:
    contract = _contract(raw)
    [found] = cannot_pass(contract)
    assert sorted(found.checks) == sorted(raw)
    assert any(found.flag in line for line in approval_flags(contract))  # the same words as beside the checks


def test_the_two_checks_a_model_drafted_twice_stop_yes() -> None:
    """The contract of #312, as it was drafted and approved. Each check names its task after itself."""
    drafted = Path(__file__).parent / "fixtures" / "drafted_contracts" / "star.json"
    [found] = cannot_pass(Contract.model_validate(json.loads(drafted.read_text(encoding="utf-8"))))
    assert found.checks == ["starred-only-empty", "star-while-filtered"]


DELETED = [*_add("q7 alpha"), _press("Delete", ALPHA)]
UNDO = {"role": "button", "name": "Undo"}
COPIED = {"role": "button", "name": "Copied", "within": ALPHA}
SEARCH = {"label": "Search"}


def _search(words: str) -> dict[str, Any]:
    return {"action": "fill", "target": SEARCH, "value": words}


@pytest.mark.parametrize(
    "raw",
    [
        # Shown for a moment, or while something goes on: one check sees it, the next one sees that it went.
        _pair(SAVED, SAVED, _sees({"text": "Saved"}), _gone({"text": "Saved"})),
        _pair(SAVED, SAVED, _sees({"role": "status", "name": "Saved"}), _gone({"role": "status", "name": "Saved"})),
        _pair(SAVED, SAVED, _none({"role": "progressbar"}), _sees({"role": "progressbar"})),
        _pair(SAVED, SAVED, _sees({"test_id": "spinner"}), _gone({"test_id": "spinner"})),
        _pair(SAVED, SAVED, _sees({"role": "button", "name": "Saving…"}), _gone({"role": "button", "name": "Saving…"})),
        _pair(DELETED, [*DELETED, _press("Undo", {"role": "status"})], _gone({**UNDO, "within": {"role": "status"}}), _sees(ALPHA)),
        _pair(DELETED, [*DELETED, _press("Close", {"role": "dialog"})], _gone({"role": "dialog"}), _sees(ALPHA)),
        _pair(DELETED, [*DELETED, {"action": "click", "target": {"text": "Undo"}}], _gone({"text": "Undo"}), _sees(ALPHA)),
        # Away while the request of its own press runs.
        _pair(_add("q7 alpha"), [*_add("q7 alpha"), _press("Add")], _gone({"role": "button", "name": "Add"}), _sees(ALPHA)),
        # What the steps did not make can be there, or be so, for a moment whatever it is.
        _pair(SAVED, SAVED, _sees(PUBLISH), _gone(PUBLISH)),
        _pair(SAVED, SAVED, _none(PUBLISH), _sees(PUBLISH)),
        _pair(SAVED, SAVED, _sees({"role": "heading", "name": "Your loans"}), _gone({"role": "heading", "name": "Your loans"})),
        _pair(STARRED_ONLY, [*STARRED_ONLY, _press("Star", ALPHA)], _none({"role": "listitem"}), _sees(ALPHA)),
        _pair(TICKED, TICKED, {"kind": "checked", "target": PAID}, {"kind": "unchecked", "target": PAID}),
        _pair(_add("Paid"), _add("Paid"), {"kind": "checked", "target": PAID}, {"kind": "unchecked", "target": PAID}),
        # Nor is what is in the element that they made, or only names it.
        _pair(_add("q7 alpha"), [*_add("q7 alpha"), _press("Delete", ALPHA)], _gone({"role": "button", "name": "Delete", "within": ALPHA}), _sees(ALPHA)),
        _pair(_add("q7 alpha"), [*_add("q7 alpha"), _press("Undo", ALPHA)], _gone({**UNDO, "within": ALPHA}), _gone(ALPHA)),
        _pair([*_add("q7 alpha"), _press("Copy", ALPHA)], [*_add("q7 alpha"), _press("Copy", ALPHA)], _sees(COPIED), _gone(COPIED)),
        _pair(_add("q7 alpha"), _add("q7 alpha"), _sees({"text": "q7 alpha added"}), _gone({"text": "q7 alpha added"})),
        _pair(_add("q7 alpha"), _add("q7 alpha"), _sees({"role": "status", "name": "q7 alpha added"}), _gone({"role": "status", "name": "q7 alpha added"})),
        _pair(_add("q7 alpha"), _add("q7 alpha"), _sees({"text": "q7 alpha"}), _gone({"text": "q7 alpha"})),
    ],
    ids=[
        "a text", "a status", "a progress bar", "a test id", "a button that says what goes on", "in a message", "a dialog", "a text that is pressed", "the button that was pressed",
        "a button", "none and one", "a heading", "none of any item", "ticked and not", "ticked and not, with the name that was typed",
        "a button in the item", "undo in the item", "copied, in the item", "a message about the item", "a status about the item", "only its text",
    ],
)
def test_what_is_shown_for_a_moment_is_no_contradiction_that_stops_yes(raw: dict[str, Any]) -> None:
    contract = _contract(raw)
    assert cannot_pass(contract) == []
    assert any(CANNOT_BOTH in flag or OPPOSITE in flag for flag in approval_flags(contract)), "still flagged for the person who approves"


SEND = [{"action": "fill", "target": {"label": "Message"}, "value": "Hello"}, _press("Send")]
COPY, CART, IMPORT, ORDER, LIKE = ([_press(name)] for name in ("Copy", "Add to cart", "Import contacts", "Order", "Like"))
DROP = [_press("Delete", {"role": "listitem", "name": "Milk"})]
DONE, MORE = {"role": "checkbox", "name": "Done"}, {"action": "click", "target": {"text": "More"}}


def _button(name: str) -> dict[str, Any]:
    return {"role": "button", "name": name}


def _heading(name: str) -> dict[str, Any]:
    return {"role": "heading", "name": name}


@pytest.mark.parametrize(
    "checks",
    [
        [(SEND, _sees(_button("Stop"))), (SEND, _gone(_button("Stop")), _sees({"text": "help you today"})), ([*SEND, _press("Stop")], _sees({"text": "(stopped)"}))],
        [(COPY, _sees(_button("Copied"))), (COPY, _sees(_button("Copy")), _gone(_button("Copied")))],
        [(CART, _sees(_button("Added")), _sees({"text": "Cart: 1"})), (CART, _gone(_button("Added")), _sees(_button("Add to cart")))],
        [(IMPORT, _sees({"text": "12 contacts imported"}), _gone(_button("Cancel import"))), ([*IMPORT, _press("Cancel import")], _sees({"text": "Import cancelled"}))],
        [(DROP, _gone(_button("Undo"))), ([*DROP, _press("Undo")], _sees({"role": "listitem", "name": "Milk"}))],
        [(ORDER, _sees(_heading("Thank you"))), (ORDER, _sees(_heading("Shop")), _gone(_heading("Thank you")))],
        [(LIKE, _sees(_button("Unlike"))), (LIKE, _gone(_button("Unlike")), _sees({"text": "Could not like"}))],
        [(_tick(DONE), {"kind": "checked", "target": DONE}), (_tick(DONE), _sees({"text": "Could not save"}), {"kind": "unchecked", "target": DONE})],
        [([MORE], _sees(_button("Archive"))), ([MORE, MORE], _gone(_button("Archive")))],
    ],
    ids=["stop while a reply is written", "copied", "added to the cart", "cancel an import", "undo", "a heading that goes", "a like rolled back", "a tick rolled back", "opens and closes"],
)
def test_two_checks_that_a_right_app_passed_do_not_stop_yes(checks: list[tuple[Any, ...]]) -> None:
    """A reviewer replayed each of these on a small app that does what its goal says, and it passed all of them."""
    assert cannot_pass(_contract({f"check-{at}": {"steps": steps, "expect": expect} for at, (steps, *expect) in enumerate(checks)})) == []


@pytest.mark.parametrize("control", ["Undo", "Undo delete", "Restore", "Restore Buy oat milk", "Cancel"])
def test_a_deleted_row_that_can_be_taken_back_for_a_moment_does_not_stop_yes(control: str) -> None:
    """An app shows "Undo" in the deleted row for a second or two: one check waits until it is gone, the other presses it before (#568)."""
    deleted = [*_add("Buy oat milk"), _press("Delete", MILK)]
    pair = {"delete": {"steps": deleted, "expect": [_gone(MILK)]}, "undo": {"steps": [*deleted, _press(control, MILK)], "expect": [_sees(MILK)]}}
    contract = _contract(pair)
    assert cannot_pass(contract) == []
    [said] = [flag for flag in contract_gaps(contract) if CANNOT_BOTH in flag]  # a person is still told
    assert "Both can pass where that is there for a moment" in said


@pytest.mark.parametrize("step", [_press("Edit", MILK), _press("Delete", MILK), {"action": "fill", "target": {"label": "Undo note", "within": MILK}, "value": "x"}, {"action": "click", "target": MILK}])
def test_any_other_step_in_a_row_that_has_to_be_gone_still_stops_yes(step: dict[str, Any]) -> None:
    deleted = [*_add("Buy oat milk"), _press("Delete", MILK)]
    pair = {"delete": {"steps": deleted, "expect": [_gone(MILK)]}, "again": {"steps": [*deleted, step], "expect": [_sees(MILK)]}}
    [found] = cannot_pass(_contract(pair))
    assert found.checks == ["delete", "again"]
    assert cannot_pass(_contract({"not-listed": NOT_LISTED, "undone": {**DELETES, "steps": [*_add("Buy oat milk"), _press("Undo", MILK)]}}))  # nothing was taken away yet


def _finds(first: str, second: str, gone: dict[str, Any], opens: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return _pair([_search(first)], [_search(second), _press("Open", opens)], _gone(gone), _sees({"role": "heading", "name": "Open"}))


def _row(name: str) -> dict[str, Any]:
    return {"role": "row", "name": name}


@pytest.mark.parametrize(
    "raw",
    [
        _finds("MILK", "milk", _row("milk"), _row("milk")),
        _pair([_search("q1 report")], [_search("q3 report"), _press("q3 report", role="link")], _gone({"role": "link", "name": "q1 report"}), _sees({"text": "Q3"})),
        dict(zip(("in-progress", "past-due"), _finds("in-progress", "past-due", _row("in-progress"), _row("past-due")).values(), strict=True)),
    ],
    ids=["a capital letter", "a quarter", "a state that is the check's name too"],
)
def test_steps_that_only_look_the_same_are_no_contradiction_that_stops_yes(raw: dict[str, Any]) -> None:
    assert cannot_pass(_contract(raw)) == []


def test_gone_is_one_of_exactly_that_name_and_the_step_may_press_a_longer_one() -> None:
    """ "Exactly q7 alpha" is gone while "q7 alpha, done" is there, and the step may press that (#346)."""
    presses = [*_add("q7 alpha"), _press("q7 alpha", role="listitem")]
    assert len(cannot_pass(_contract(_pair(_add("q7 alpha"), presses, _gone(ALPHA), _sees(BETA))))) == 1
    assert cannot_pass(_contract(_pair(_add("q7 alpha"), presses, {**_gone(ALPHA), "exactly": True}, _sees(BETA)))) == []


STARS = "Tasks can be starred, and 'Starred only' shows just the starred ones"
VIEWS = "A todo list with filters. 'Active' shows only the tasks that are not completed."
PINS = "Entries can be pinned. Pinned entries are listed first. Pressing Pin again unpins the entry."
OPEN_FIRST = "Open tasks are shown first, then the completed ones."
CHOSEN = {"action": "select", "target": {"label": "Status"}, "value": "Applied"}
STATUS_PAGE = '- combobox "Status":\n  - option "Open"\n  - option "Applied"'
ASCENDING = {"kind": "order", "target": {"role": "listitem"}, "by": "text", "direction": "ascending"}


@pytest.mark.parametrize(
    ("raw", "goal", "seen"),
    [
        # What reads words of the goal is wrong on apps that do what the goal says.
        ({"steps": [*_add("q7 alpha"), _press("Active"), _press("Complete", ALPHA)], "expect": [_gone(ALPHA)]}, VIEWS, None),
        ({"steps": [*STARRED_ONLY, _press("Star", ALPHA)], "expect": [_sees(ALPHA)]}, STARS, None),
        # An option of a select today. The change may show the word beside the row as well.
        ({"steps": [CHOSEN], "expect": [_sees({"text": "Applied"})]}, "The chosen status is shown beside the job", STATUS_PAGE),
        # A text is found as a part of any text: every item may hold it.
        ({"steps": _add("Task 1"), "expect": [{**ASCENDING, "target": {"text": "Task"}}]}, GOAL, None),
        # The change adds the field.
        ({"steps": [{"action": "fill", "target": {"label": "E-mail"}, "value": "a@b.c"}], "expect": [_sees({"text": "Sent"})]}, "Add a contact form", '- heading "Contact"'),
        ({**READS_BACK}, GOAL, None),
    ],
    ids=["a view of what is not done", "in an item a filter hides", "an option", "a text in every item", "a field to come", "reads back"],
)
def test_a_flag_about_one_check_does_not_stop_yes(raw: dict[str, Any], goal: str, seen: str | None) -> None:
    contract = _contract({"one": raw}, goal)
    assert cannot_pass(contract) == []
    flags = approval_flags(contract, seen)
    assert flags, "still flagged for the person who approves"
    # And no flag says flatly what is not so: where it says that the check cannot pass, it says when it can.
    for flag in flags:
        if re.search(r"cannot (?:pass|run)|no correct app", flag):
            assert re.search(r"\b(?:unless|if|where|while)\b", flag.partition("no correct app")[2] or flag), flag


def test_an_order_the_goal_asks_for_has_no_flag_at_all() -> None:
    """Both were said to pass in no correct app, and a right app passes them (#551)."""
    open_first = {"steps": [*_add("q7 beta"), *_add("q7 alpha"), _press("Complete", BETA)], "expect": [ASCENDING]}
    twice = {"steps": [*_add("q7 alpha"), *_add("q7 beta"), _press("Pin", BETA), _press("Pin", BETA)], "expect": [ASCENDING]}
    assert approval_flags(_contract({"one": open_first}, OPEN_FIRST)) == approval_flags(_contract({"one": twice}, PINS)) == []


def test_a_check_that_has_flags_of_both_kinds_is_counted_in_both() -> None:
    both = {**CONTRADICT, "reads-back": READS_BACK, "not-listed": {**NOT_LISTED, "expect": NOT_LISTED["expect"][:1]}}
    short = in_short(_contract(both))
    assert [one.checks for one in short.cannot_pass] == [["not-listed", "deletes"]]
    # Of the others: "not-listed" only says what is gone, and "reads-back" reads what it typed.
    assert short.others == 2 and short.together == 0


# -- where an issue is approved --------------------------------------------------------------------------------------


def test_the_comment_on_an_issue_says_it_to_the_person_who_approves_there() -> None:
    """In the issue flow a person approves with a comment, and no flag stood beside the checks."""
    comment = draft_comment(_contract(CONTRADICT), None)
    [line] = [line for line in comment.splitlines() if "No correct app can pass" in line]
    assert "not-listed" in line and "deletes" in line and "cannot both pass" in line
    assert comment.index(line) < comment.index("**To build it,**")
    assert "No correct app can pass" not in draft_comment(_contract({"reads-back": READS_BACK}), None)
    # What a check names is a model's text: nobody is notified by it.
    item = {"role": "listitem", "name": "@octocat"}
    pinged = {"steps": _add("@octocat"), "expect": [_gone(item)]}
    presses = {"steps": [*_add("@octocat"), _press("Delete", item)], "expect": [_sees({"text": "0 left"})]}
    pings = draft_comment(_contract({"a": pinged, "b": presses}), None)
    assert "cannot both pass" in pings and "@octocat" not in pings.split("```")[0]


HOSTILE = "x\n\x1b[31mred\x1b[0m [bold]b[/bold] <img src=x onerror=1> \u202eabc " + "A" * 3000


def _hostile() -> dict[str, dict[str, Any]]:
    """The two, with an item and a check that a hostile page named."""
    item = {"role": "listitem", "name": HOSTILE}
    gone, presses = {"steps": _add(HOSTILE), "expect": [_gone(item)]}, {"steps": [*_add(HOSTILE), _press("Delete", item)], "expect": [_sees({"text": "0 left"})]}
    return {f"a {HOSTILE[:60]}": gone, "b": presses}


def _is_harmless(text: str) -> bool:
    return not {"\n", "\x1b", "\u202e"} & set(text) and "A" * 500 not in text and len(text) < 1500


def test_the_text_of_a_check_is_one_line_of_the_refusal_the_event_and_the_comment(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    contract = _contract(_hostile())
    why, next_step = no_app_passes(ContractStore(project), contract.id, cannot_pass(contract))
    assert "cannot both pass" in why and _is_harmless(why) and _is_harmless(next_step.replace(str(project), "")), why
    [line] = [line for line in draft_comment(contract, None).splitlines() if "No correct app can pass" in line]
    assert _is_harmless(line) and "<img" not in line, line
    _drafter(monkeypatch, dict(zip("ab", _hostile().values(), strict=True)))
    end = json.loads(_run(project, GOAL, "--yes", "--json").output.strip().splitlines()[-1])
    assert "cannot both pass" in end["reason"] and _is_harmless(end["reason"].replace(str(project), "")), end["reason"]


def test_many_findings_are_not_all_in_the_refusal(tmp_path: Path) -> None:
    raw = {f"no-{n}": {"steps": [*_add(f"task {n}")], "expect": [_gone({"role": "listitem", "name": f"task {n}"})]} for n in range(9)}
    raw |= {f"has-{n}": {"steps": [*_add(f"task {n}"), _press("Delete", {"role": "listitem", "name": f"task {n}"})], "expect": [_sees({"text": "Sent"})]} for n in range(9)}
    found = cannot_pass(_contract(raw))
    why, _next = no_app_passes(ContractStore(tmp_path), "drafted", found)
    assert len(found) == 9 and why.count("cannot both pass") == 3 and "6 more like it" in why
