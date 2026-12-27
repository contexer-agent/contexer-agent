"""``--yes`` pays for no coding turn on checks that Contexer itself says no correct app can pass (#317).

Two kinds of finding were one: "no correct app passes this" and "this may prove too little" were both a flag, and
``--yes`` read neither. The first kind now stops ``--yes`` before any coding turn. Each rule is of that kind only for
what it knows from the checks: where the app's own data, its layout or the change can make the check right, it is not.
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
from contexer.contract import Contract, ContractStore
from contexer.contract.kinds import cannot_pass, in_short
from contexer.contract.lint import approval_flags, flagged_lines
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


# After the same steps one expects the button gone, and the other presses it. Neither has a flag of its own.
NO_DELETE = {"steps": _add("Buy oat milk"), "expect": [_gone({"role": "button", "name": "Delete", "within": MILK}), _sees({"text": "1 left"})]}
DELETES = {"steps": [*_add("Buy oat milk"), _press("Delete", MILK)], "expect": [_sees({"text": "0 left"})]}
CONTRADICT = {"no-delete": NO_DELETE, "deletes": DELETES}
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
    assert stored.status == "draft" and [c.id for c in stored.criteria] == ["no-delete", "deletes"]
    said = out[out.index("Not approved") :]
    assert "[no-delete]" in said and "[deletes]" in said and "no correct app can pass" in said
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
    assert any("[no-delete] and [deletes] cannot both pass" in flag for flag in run["approved_flags"])
    end = out[out.index("Failed checks") :]
    assert "no correct app can pass [no-delete] and [deletes]" in end
    report = _plain((Path(run["run_dir"]) / "report.html").read_text(encoding="utf-8"))
    assert "no correct app can pass [no-delete] and [deletes]" in report and "cannot both pass" in report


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
    assert "No correct app can pass [no-delete] and [deletes]" in warned and "may prove less" not in warned, out
    assert _only(project).status == "draft" and not _coded(project)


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
    assert result.exit_code == 2 and "[no-delete] and [deletes]" in out and "--approve-anyway" in out, out
    assert store.load("drafted").status == "draft" and not (project / ".contexer" / "runs").exists()
    # A person who approved it has read the flags: --yes has nothing to approve then.
    store.approve("drafted", by="ada")
    assert "Not approved" not in _plain(_run(project, "--contract", "drafted", "--yes").output)


def test_a_tool_that_reads_events_gets_the_reason_and_the_checks(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _drafter(monkeypatch, CONTRADICT)
    result = _run(project, GOAL, "--yes", "--json")
    end = json.loads(result.output.strip().splitlines()[-1])
    assert (end["event"], end["terminal"], end["exit_code"], end["attempts"]) == ("end", "needs_human", 2, 0)
    assert "[no-delete]" in end["reason"] and "[deletes]" in end["reason"] and "--approve-anyway" in end["reason"]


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
        assert "[no-delete] and [deletes]" in answer["why"] and "--approve-anyway" in answer["why"] and "nothing was built" not in answer["why"]


def test_the_override_without_yes_is_refused(project: Path) -> None:
    result = _run(project, GOAL, "--approve-anyway")
    assert result.exit_code == 2 and "--approve-anyway goes with --yes" in _plain(result.output)


# -- which finding is of which kind ---------------------------------------------------------------------------------

STARS = "Tasks can be starred, and 'Starred only' shows just the starred ones"
ONLY = {"action": "click", "target": {"role": "checkbox", "name": "Starred only"}}
ALPHA = {"role": "listitem", "name": "q7 alpha"}
BETA = {"role": "listitem", "name": "q7 beta"}
SAVED = [_press("Save")]
PINS = "Entries can be pinned. Pinned entries are listed first."


def _order(*names: str) -> dict[str, Any]:
    steps = [step for name in names for step in _add(name)]
    return {"steps": [*steps, _press("Pin", BETA)], "expect": [{"kind": "order", "target": {"role": "listitem"}, "by": "text", "direction": "ascending"}]}


@pytest.mark.parametrize(
    ("raw", "goal", "named"),
    [
        (CONTRADICT, GOAL, [["no-delete", "deletes"]]),
        ({"on": {"steps": SAVED, "expect": [_sees({"text": "Saved"})]}, "off": {"steps": SAVED, "expect": [_gone({"text": "Saved"})]}}, GOAL, [["on", "off"]]),
        ({"stars": {"steps": [*_add("q7 alpha"), ONLY, _press("Star", ALPHA)], "expect": [_sees(ALPHA)]}}, STARS, [["stars"]]),
        ({"first": _order("q7 beta", "q7 alpha")}, PINS, [["first"]]),
    ],
    ids=["two that cannot both pass", "two opposites", "inside an item the filter hides", "an order against the goal"],
)
def test_no_correct_app_can_pass_these(raw: dict[str, Any], goal: str, named: list[list[str]]) -> None:
    contract = _contract(raw, goal)
    found = cannot_pass(contract)
    assert [one.checks for one in found] == named
    shown = approval_flags(contract)  # the same words as beside the checks
    assert all(any(one.flag in line for line in shown) for one in found)


MEMBERS = "Talks have members, and a talk can be for members only"
SEEN_NOTE = '- list:\n  - listitem "Card 2":\n    - button "Delete note"\n- checkbox "With notes only"'
FORM_STAR = {"action": "check", "target": {"role": "checkbox", "name": "Starred"}}
CHOSEN = {"action": "select", "target": {"label": "Status"}, "value": "Applied"}
STATUS_PAGE = '- combobox "Status":\n  - option "Open"\n  - option "Applied"'


@pytest.mark.parametrize(
    ("raw", "goal", "seen"),
    [
        # The app's own data gives the card a note: the filter keeps it, and deleting the note hides it.
        (
            {"steps": [_press("With notes only", role="checkbox"), _press("Delete note", {"role": "listitem", "name": "Card 2"})], "expect": [_gone({"role": "listitem", "name": "Card 2"})]},
            "'With notes only' shows just the cards with a note",
            SEEN_NOTE,
        ),
        # Starred in the form it is added with.
        ({"steps": [_add("q7 alpha")[0], FORM_STAR, _add("q7 alpha")[1], ONLY, _press("Unstar", ALPHA)], "expect": [_gone(ALPHA)]}, STARS, None),
        # A field of the form, named like a filter.
        ({"steps": [_add("q7 alpha")[0], _press("Members only", role="checkbox"), _add("q7 alpha")[1], _press("Add member", ALPHA)], "expect": [_sees(ALPHA)]}, MEMBERS, None),
        # The app has q7 alpha already, and pinned it may be.
        ({"steps": [*_add("q7 beta"), _press("Pin", BETA)], "expect": [_order("q7 beta")["expect"][0], _sees(ALPHA)]}, PINS, None),
        # An option of a select today. The change may show the word beside the row as well.
        ({"steps": [CHOSEN], "expect": [_sees({"text": "Applied"})]}, "The chosen status is shown beside the job", STATUS_PAGE),
        # A text is found as a part of any text: every item may hold it.
        ({"steps": _add("Task 1"), "expect": [{"kind": "order", "target": {"text": "Task"}, "by": "text", "direction": "ascending"}]}, GOAL, None),
        # The change adds the field.
        ({"steps": [{"action": "fill", "target": {"label": "E-mail"}, "value": "a@b.c"}], "expect": [_sees({"text": "Sent"})]}, "Add a contact form", "- heading \"Contact\""),
        ({**READS_BACK}, GOAL, None),
    ],
    ids=["seeded with it", "given in the form", "a field named like a filter", "an item of the app", "an option", "a text in every item", "a field to come", "reads back"],
)
def test_a_correct_app_can_pass_these_so_they_do_not_stop_yes(raw: dict[str, Any], goal: str, seen: str | None) -> None:
    contract = _contract({"one": raw}, goal)
    assert cannot_pass(contract, seen) == []
    flags = approval_flags(contract, seen)
    assert flags, "still flagged for the person who approves"
    # And no flag says flatly what is not so: where it says that the check cannot pass, it says when it can.
    for flag in flags:
        if re.search(r"cannot (?:pass|run)|no correct app", flag):
            assert re.search(r"\b(?:unless|if|where|while)\b", flag), flag


def test_a_check_that_has_flags_of_both_kinds_is_counted_in_both() -> None:
    both = {"stars": {"steps": [*_add("q7 alpha"), ONLY, _press("Star", ALPHA)], "expect": [_gone(ALPHA)]}, "reads-back": READS_BACK}
    short = in_short(_contract(both, STARS))
    assert [one.checks for one in short.cannot_pass] == [["stars"]]
    # Only gone, reads back. And of the filter: never read while it is on, never turned off again, never empty.
    assert short.others == 2 and short.together == 3


# -- where an issue is approved --------------------------------------------------------------------------------------


def test_the_comment_on_an_issue_says_it_to_the_person_who_approves_there() -> None:
    """In the issue flow a person approves with a comment, and no flag stood beside the checks."""
    comment = draft_comment(_contract(CONTRADICT), None)
    [line] = [line for line in comment.splitlines() if "No correct app can pass" in line]
    assert "no-delete" in line and "deletes" in line and "cannot both pass" in line
    assert comment.index(line) < comment.index("**To build it,**")
    assert "No correct app can pass" not in draft_comment(_contract({"reads-back": READS_BACK}), None)
    # What a check names is a model's text: nobody is notified by it.
    pinged = {"steps": _add("x"), "expect": [_gone({"text": "@octocat"})]}
    presses = {"steps": [*_add("x"), {"action": "click", "target": {"text": "@octocat"}}], "expect": [_sees({"text": "0 left"})]}
    assert "@octocat" not in draft_comment(_contract({"a": pinged, "b": presses}), None).split("```")[0]
