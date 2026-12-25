"""An approved contract that has never passed is an earlier promise only as far as it works (#319).

`contexer run --yes` approves the drafted checks before the coding agent starts. A run stopped then leaves an
approved contract for something nobody built. The next run must not count its checks as already failing, tell the
coding agent to keep it, or approve a second contract for the same goal. But `contexer contract approve` also
notes contracts of features the app already has, so the replay before the first turn asks the app: a check that
passes there is guarded like any earlier one. A contract that passed once, or of which nothing is known, counts as
an earlier one, and the merge gate replays every approved contract as before.

The last tests drive a browser; the ones above them answer each replay from a table, or replay nothing.
"""

from __future__ import annotations

import asyncio
import json
import re
import signal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.agents import ScriptedAgent
from contexer.cli import app as cli
from contexer.cli import run_cli
from contexer.contract import Contract, ContractStore, history, unproven
from contexer.contract.unproven import never_passed, note_approval, note_passed, note_path, same_goal
from contexer.controller import RunOutcome, RunSettings
from contexer.gate import ContractOutcome, decide
from contexer.gate.grounding import Grounding
from contexer.gate.session import VerificationSession
from contexer.graph import GraphController, facts, nodes
from contexer.intent.store import IntentSpec, IntentStore
from contexer.verification.checks import CheckResult
from contexer.verification.models import CriterionResult, VerificationResult
from tests.fakes import AgentScript, submit
from tests.loop_helpers import (
    CONTRACT_ID,
    COUNT_BUG_JS,
    GOOD_JS,
    RecordingAgent,
    contract,
    contract_checks,
    copy_todo,
    fast_runner,
    wait_in_run,
)

NEW_GOAL = "Users can add tasks and see how many are left to do"
OTHER_GOAL = "The page heading says what the list is for"


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return copy_todo(tmp_path)


def _part(project: Path, cid: str, goal: str, checks: list[str], *, approved: bool = True) -> Contract:
    """A contract with some of the fixture's checks, saved in the project."""
    whole = ContractStore(project).load(CONTRACT_ID)
    criteria = [c for c in whole.criteria if c.id in checks]
    made = whole.model_copy(update={"id": cid, "goal": goal, "criteria": criteria, "approval": None})
    made = made.approved_by("tester") if approved else made
    ContractStore(project).save(made)
    return made


def _approved_in_a_run(project: Path, cid: str, goal: str, checks: list[str]) -> Contract:
    draft = _part(project, cid, goal, checks, approved=False)
    note_approval(project, draft)
    return ContractStore(project).approve(cid, by="tester")


# -- the note ----------------------------------------------------------------------------------------


def test_a_contract_a_run_approved_has_never_passed_until_its_checks_all_pass(project: Path) -> None:
    built = _approved_in_a_run(project, "count", NEW_GOAL, ["add-shows-task"])
    contracts = ContractStore(project).list()

    assert [c.id for c in never_passed(project, contracts)] == ["count"]  # the fixture's own has no note
    assert same_goal(project, contracts, f"  {NEW_GOAL}\n") == built
    assert same_goal(project, contracts, OTHER_GOAL) is None
    assert project not in note_path(project, "count").parents  # not where the coding agent works
    assert "unproven" not in ContractStore(project).path_for("count").read_text(encoding="utf-8")

    note_passed(project, contracts)
    assert never_passed(project, contracts) == []


def test_a_contract_with_no_note_counts_as_an_earlier_one(project: Path) -> None:
    contracts = ContractStore(project).list()
    assert never_passed(project, contracts) == []
    note_passed(project, contracts)
    assert not note_path(project, CONTRACT_ID).parent.exists()  # nothing to say, so nothing is written (a CI job's home stays as it is)

    _approved_in_a_run(project, "count", NEW_GOAL, ["add-shows-task"])
    note_path(project, "count").write_text("[half a fil", encoding="utf-8")
    assert never_passed(project, ContractStore(project).list()) == []


def test_a_correction_of_checks_that_passed_does_not_make_them_new(project: Path) -> None:
    before = _approved_in_a_run(project, "count", NEW_GOAL, ["add-shows-task"])
    changed = before.model_copy(update={"criteria": contract(project).criteria[:2]})

    note_approval(project, changed)  # corrected before it ever passed: it still has not
    now = changed.approved_by("tester")
    assert never_passed(project, [now]) == [now] and never_passed(project, [before]) == []

    note_passed(project, [now])
    note_approval(project, before.model_copy(update={"approval": now.approval}))  # corrected after it passed
    assert never_passed(project, [before]) == []


def test_a_contract_a_person_changed_by_hand_counts_as_an_earlier_one(project: Path) -> None:
    noted = _approved_in_a_run(project, "count", NEW_GOAL, ["add-shows-task"])
    by_hand = noted.model_copy(update={"goal": OTHER_GOAL}).approved_by("a person")
    assert never_passed(project, [by_hand]) == []


def test_a_pass_that_cannot_be_recorded_is_said(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    built = _approved_in_a_run(project, "count", NEW_GOAL, ["add-shows-task"])
    real, tries = Path.unlink, []

    def held(self: Path, *args: Any, **kwargs: Any) -> None:
        if self == note_path(project, "count"):
            tries.append(self)
            if len(tries) != 7:
                raise PermissionError("another program has it open")
        real(self, *args, **kwargs)

    monkeypatch.setattr(unproven, "WAIT", 0.0)
    monkeypatch.setattr(Path, "unlink", held)
    said = note_passed(project, [built])
    assert "count" in said and str(note_path(project, "count")) in said and len(tries) == 5
    assert note_passed(project, [built]) == ""  # the second try of this one works
    assert never_passed(project, [built]) == []


def test_two_programs_at_once_lose_no_note(project: Path) -> None:
    """Each contract has its own file, so a pass of one cannot be written over by the approval of another."""
    from concurrent.futures import ThreadPoolExecutor

    drafts = [_part(project, f"c{n}", f"Goal {n}", ["add-shows-task"], approved=False) for n in range(20)]
    for draft in drafts[:10]:
        note_approval(project, draft)
    with ThreadPoolExecutor(8) as pool:
        passes = [pool.submit(note_passed, project, [d.approved_by("t")]) for d in drafts[:10]]
        notes = [pool.submit(note_approval, project, d) for d in drafts[10:]]
        assert [p.result() for p in passes] == [""] * 10 and [n.result() for n in notes] == [None] * 10
    approved = [d.approved_by("t") for d in drafts]
    assert [c.id for c in never_passed(project, approved)] == [d.id for d in drafts[10:]]
    assert not list(note_path(project, "c0").parent.glob("*.tmp"))


def test_a_note_that_cannot_be_written_or_cleaned_up_ends_nothing(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    draft = _part(project, "count", NEW_GOAL, ["add-shows-task"], approved=False)

    def refused(*_a: Any, **_k: Any) -> None:
        raise PermissionError("another program has it open")

    monkeypatch.setattr(unproven, "WAIT", 0.0)
    monkeypatch.setattr(unproven.os, "replace", refused)
    monkeypatch.setattr(Path, "unlink", refused)
    note_approval(project, draft)
    assert never_passed(project, [draft.approved_by("t")]) == []


@pytest.mark.parametrize("fails", ["--verify", "ls-tree", "show"])
@pytest.mark.parametrize("how", ["times out", "refuses"])
def test_a_last_commit_git_cannot_read_may_hold_the_approval(
    project: Path, monkeypatch: pytest.MonkeyPatch, fails: str, how: str
) -> None:
    import subprocess

    _part(project, "count", NEW_GOAL, ["add-shows-task"])
    _commit(project, "count")
    assert history.approved_in_last_commit(project, "count") and not history.approved_in_last_commit(project, "other")
    real = subprocess.run

    def run(args: list[str], **kwargs: Any) -> Any:
        if fails not in args:
            return real(args, **kwargs)
        if how == "times out":
            raise subprocess.TimeoutExpired(args, 30)
        return subprocess.CompletedProcess(args, 128, b"", b"fatal")

    monkeypatch.setattr(history.subprocess, "run", run)
    assert history.approved_in_last_commit(project, "count")


# -- `contexer contract approve` -------------------------------------------------------------------------


def _git(project: Path, *args: str) -> None:
    import subprocess

    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=project, check=True, capture_output=True)


def _commit(project: Path, cid: str) -> None:
    _git(project, "init", "-q")
    _git(project, "add", "-f", f".contexer/contracts/{cid}.json")
    _git(project, "commit", "-qm", "approved")


def _approve(project: Path, cid: str) -> list[str]:
    result = CliRunner().invoke(cli, ["contract", "approve", cid, "--dir", str(project), "--by", "t"])
    assert result.exit_code == 0, result.output
    return [c.id for c in never_passed(project, ContractStore(project).list())]


def test_a_first_approval_by_hand_of_a_drafted_contract_is_noted(project: Path) -> None:
    store = ContractStore(project)
    drafted = _part(project, "count", NEW_GOAL, ["add-shows-task"], approved=False).model_copy(update={"source": "llm"})
    store.save(drafted)
    assert _approve(project, "count") == ["count"]

    note_passed(project, store.list())
    assert _approve(project, "count") == []  # approved again: it may have passed
    store.save(store.load("count").model_copy(update={"goal": OTHER_GOAL}))
    assert _approve(project, "count") == []


def test_a_contract_written_by_hand_is_not_noted_when_approved_by_hand(project: Path) -> None:
    ContractStore(project).save(_part(project, "count", NEW_GOAL, ["add-shows-task"], approved=False).model_copy(update={"source": "user"}))
    assert _approve(project, "count") == []


def test_a_contract_the_last_commit_holds_approved_is_not_noted(project: Path) -> None:
    store = ContractStore(project)
    drafted = _part(project, "count", NEW_GOAL, ["add-shows-task"]).model_copy(update={"source": "llm"})
    store.save(drafted)
    _commit(project, "count")
    store.save(drafted.model_copy(update={"approval": None}))
    assert _approve(project, "count") == []


def test_approving_by_hand_names_the_older_contract_of_the_goal(project: Path) -> None:
    _approved_in_a_run(project, "count", NEW_GOAL, ["add-shows-task"])
    _part(project, "count-2", NEW_GOAL, ["loads-clean"], approved=False)
    result = CliRunner().invoke(cli, ["contract", "approve", "count-2", "--dir", str(project), "--by", "t"])
    assert "contexer contract remove count`" in _plain(result.output)
    assert ContractStore(project).load("count").status == "approved"  # nothing is removed by an approval by hand


def _intent_not_utf8(project: Path, goal: str) -> Path:
    path = IntentStore(project).save(IntentSpec(id=IntentStore(project).id_for(goal), goal=goal))
    path.write_bytes(path.read_text(encoding="utf-8").encode("utf-16"))
    return path


def test_a_contract_is_approved_when_its_intent_file_is_not_utf8(project: Path) -> None:
    """The intent is only hashed there, to see later whether it changed: it says nothing about the checks."""
    _intent_not_utf8(project, NEW_GOAL)
    ContractStore(project).save(_part(project, "count", NEW_GOAL, ["add-shows-task"], approved=False).model_copy(update={"source": "llm"}))
    assert _approve(project, "count") == ["count"]
    assert ContractStore(project).load("count").status == "approved"


def test_a_command_that_needs_an_intent_it_cannot_read_names_the_file(project: Path) -> None:
    path = _intent_not_utf8(project, NEW_GOAL)
    result = CliRunner().invoke(cli, ["test", NEW_GOAL, "--dir", str(project)])
    assert result.exit_code == 3 and path.name in "".join(result.output.split()) and "UTF-8" in result.output, result.output


# -- the approval of a run without a crew model ----------------------------------------------------------


def _approve_in_a_run(project: Path) -> str:
    """The new checks of NEW_GOAL, approved with --yes beside `count`, which never passed. What was printed."""
    draft = _part(project, "count-2", NEW_GOAL, ["loads-clean"], approved=False).model_copy(update={"source": "llm"})
    console = Console(record=True, width=400)
    run_cli._approve(console, ContractStore(project), draft, True)
    return _plain(console.export_text())


def test_what_an_approval_replaced_is_printed(project: Path) -> None:
    _approved_in_a_run(project, "count", NEW_GOAL, ["add-shows-task"])
    assert "count-2 replaces count" in _approve_in_a_run(project)
    assert not ContractStore(project).exists("count") and not note_path(project, "count").exists()


def test_a_contract_that_cannot_be_removed_is_named(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _approved_in_a_run(project, "count", NEW_GOAL, ["add-shows-task"])

    def held(*_a: Any) -> None:
        raise PermissionError("another program has it open")

    monkeypatch.setattr(ContractStore, "remove", held)
    assert "contexer contract remove count`" in _approve_in_a_run(project)


def _killed_while_removing(monkeypatch: pytest.MonkeyPatch) -> None:
    real = ContractStore.remove

    def remove(self: ContractStore, contract_id: str) -> None:
        real(self, contract_id)
        raise KeyboardInterrupt

    monkeypatch.setattr(ContractStore, "remove", remove)


def test_a_kill_while_replacing_leaves_an_approved_contract(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _approved_in_a_run(project, "count", NEW_GOAL, ["add-shows-task"])
    _killed_while_removing(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        _approve_in_a_run(project)
    assert ContractStore(project).load("count-2").status == "approved"


# -- a run beside one, stopped in its first turn: no browser -------------------------------------------


class _Waits(ScriptedAgent):
    """Keeps the prompt it was given and never returns."""

    def __init__(self) -> None:
        super().__init__([])
        self.given: list[str] = []
        self.started = asyncio.Event()

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        self.given.append(prompt)
        self.started.set()
        await asyncio.sleep(3600)


async def _first_prompt(project: Path, built: Contract, others: list[Contract]) -> tuple[str, list[str]]:
    said: list[str] = []
    agent = _Waits()
    controller = GraphController(project, agent, RunSettings(), runner=fast_runner(), on_event=lambda _k, m: said.append(m))
    task = asyncio.create_task(controller.run(built, others))
    await wait_in_run(agent.started, task, project)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    return agent.given[0], said


class _Replays:
    """Every replay of a run, answered from ``failing`` with no browser. ``asked``: the checks each one was given."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.asked: list[list[str]] = []
        self.failing: set[str] = set()
        self.nothing_works = False
        self.unreachable = 0  # how many replays, from the first, find no app

        async def verify(session: VerificationSession, app: Any, contracts: list[Contract], **kwargs: Any) -> Any:
            undefined = session.undefined_data(contracts)
            self.asked.append([f"{c.id}/{k.id}" for c in contracts for k in c.criteria])
            if undefined or len(self.asked) <= self.unreachable:
                return session.result(app, [], decide([], app_error=undefined or "the page did not load"))
            outcomes = [ContractOutcome(contract=c, verification=VerificationResult(passed=True, criteria_results=self._rows(c))) for c in contracts]
            return session.result(app, outcomes, decide(outcomes, require_approval=kwargs.get("require_approval", True)))

        monkeypatch.setattr(VerificationSession, "verify", verify)

    def _rows(self, contract: Contract) -> list[CriterionResult]:
        rows: list[CriterionResult] = []
        for c in contract.criteria:
            held = f"{contract.id}/{c.id}" not in self.failing and not self.nothing_works
            seen = CheckResult(criterion_id=c.id, passed=held)
            evidence = "seen" if held else "expected '0 left', got '1 left'"
            rows.append(CriterionResult(criterion_id=c.id, description=c.description, passed=held, evidence=evidence, method="assertion", check_result=seen))
        return rows


@pytest.fixture
def replays(monkeypatch: pytest.MonkeyPatch) -> _Replays:
    return _Replays(monkeypatch)


ADDS, COMPLETES, DELETES = "count/add-shows-task", "count/complete-decrements", "count/delete-removes-right-task"
ADDS_IN_WORDS = "Adding a task shows it in the list"


def _two(project: Path, checks: list[str], goal: str = OTHER_GOAL) -> tuple[Contract, Contract]:
    """The contract a run builds, and `count`, which was approved and never passed."""
    built = _part(project, "heading", goal, ["loads-clean"])
    unbuilt = _approved_in_a_run(project, "count", NEW_GOAL, checks)
    ContractStore(project).remove(CONTRACT_ID)
    return built, unbuilt


@pytest.mark.anyio
async def test_a_run_is_not_told_to_keep_what_never_worked_and_says_so_once(project: Path, replays: _Replays) -> None:
    built, unbuilt = _two(project, ["add-shows-task"])
    replays.failing = {ADDS}
    prompt, said = await _first_prompt(project, built, [unbuilt, built])

    assert replays.asked == [[ADDS]]
    assert "must keep working" not in prompt and NEW_GOAL not in prompt and ADDS_IN_WORDS not in prompt
    [line] = [m for m in said if "never passed" in m]
    assert "count" in line and "contexer run --contract count" in line and "contexer contract remove count" in line
    assert "got '1 left'" in line  # why, as for any earlier check
    assert not [m for m in said if "already failing" in m]
    assert never_passed(project, [unbuilt]) == [unbuilt]


@pytest.mark.anyio
async def test_a_contract_that_works_as_the_project_was_found_is_an_earlier_one_from_then_on(project: Path, replays: _Replays) -> None:
    built, unbuilt = _two(project, ["add-shows-task", "complete-decrements"])
    prompt, said = await _first_prompt(project, built, [unbuilt, built])
    assert "must keep working" in prompt and NEW_GOAL in prompt
    [line] = [m for m in said if "never passed" in m]
    assert "count" in line and "earlier" in line and "contract remove" not in line
    assert never_passed(project, [unbuilt]) == []


@pytest.mark.anyio
async def test_a_pass_before_the_first_turn_that_cannot_be_recorded_is_said(
    project: Path, replays: _Replays, monkeypatch: pytest.MonkeyPatch
) -> None:
    built, unbuilt = _two(project, ["add-shows-task"])
    monkeypatch.setattr(nodes, "note_passed", lambda *_a: "It could not be recorded.")
    _, said = await _first_prompt(project, built, [unbuilt, built])
    assert "It could not be recorded." in said


@pytest.mark.anyio
async def test_the_coding_agent_is_told_of_the_part_that_works_and_not_of_the_goal(project: Path, replays: _Replays) -> None:
    built, unbuilt = _two(project, ["add-shows-task", "complete-decrements"])
    replays.failing = {COMPLETES}
    prompt, said = await _first_prompt(project, built, [unbuilt, built])
    assert "must keep working" in prompt and ADDS_IN_WORDS in prompt
    assert NEW_GOAL not in prompt and "remaining count" not in prompt
    [line] = [m for m in said if "never passed" in m]
    assert COMPLETES in line and "contexer run --contract count" in line
    assert never_passed(project, [unbuilt]) == [unbuilt]
    assert ContractStore(project).load("count") == unbuilt  # what was approved stays as it was approved


@pytest.mark.anyio
async def test_a_run_of_an_approved_contract_names_the_other_one_of_its_goal(project: Path, replays: _Replays) -> None:
    """This run approves nothing, so nothing replaces the other: it stays approved, and is said."""
    older = _approved_in_a_run(project, "count", NEW_GOAL, ["add-shows-task"])
    built = _part(project, "count-2", NEW_GOAL, ["loads-clean"])
    replays.failing = {ADDS}
    _, said = await _first_prompt(project, built, [older, built])
    [line] = [m for m in said if "never passed" in m]
    assert "contexer contract remove count`" in line


# -- a whole run, its replays answered from the table ------------------------------------------------------


def _run(project: Path, built: Contract, turns: int = 1, **settings: Any) -> tuple[RunOutcome, list[str], RecordingAgent]:
    said: list[str] = []
    agent = RecordingAgent([{"app.js": f"{GOOD_JS}\n// turn {n}\n"} for n in range(turns)])
    settings.setdefault("max_repair_rounds", turns - 1)
    controller = GraphController(project, agent, RunSettings(**settings), runner=fast_runner(), on_event=lambda _k, m: said.append(m))
    return asyncio.run(controller.run(built, ContractStore(project).list())), said, agent


def _breaks_with(replays: _Replays, project: Path, mark: str, *labels: str) -> None:
    """``labels`` fail too while ``app.js`` holds ``mark``, which a coding turn wrote: not on the code as it was found (#370)."""
    real = replays._rows

    def rows(contract: Contract) -> list[CriterionResult]:
        without = replays.failing
        if mark in (project / "app.js").read_text(encoding="utf-8"):
            replays.failing = without | set(labels)
        try:
            return real(contract)
        finally:
            replays.failing = without

    replays._rows = rows  # type: ignore[method-assign]


def test_what_never_worked_does_not_count_and_what_worked_does(project: Path, replays: _Replays) -> None:
    built, unbuilt = _two(project, ["add-shows-task", "complete-decrements", "delete-removes-right-task"])
    replays.failing = {COMPLETES}
    outcome, said, _ = _run(project, built)

    assert outcome.terminal == "succeeded" and outcome.stale == [] and outcome.not_judged == [], outcome.reason
    assert outcome.reason == "Every check proven in the browser."
    assert replays.asked == [[ADDS, COMPLETES, DELETES], ["heading/loads-clean", ADDS, DELETES]]
    assert outcome.baseline == {"ran": True, "passed": [ADDS, DELETES], "failing": [], "never_passed": [COMPLETES]}
    assert len([m for m in said if COMPLETES in m]) == 1 and never_passed(project, [unbuilt]) == [unbuilt]


def test_a_check_of_it_that_worked_and_fails_after_a_turn_is_a_regression(project: Path, replays: _Replays) -> None:
    built, _unbuilt = _two(project, ["add-shows-task", "complete-decrements"])
    replays.failing = {COMPLETES}
    _breaks_with(replays, project, "// turn", ADDS)
    outcome, _, agent = _run(project, built, turns=2)

    assert outcome.terminal == "failed_checks" and outcome.regressions == {ADDS: 1}
    assert ADDS in agent.prompts[1] and "regression" in agent.prompts[1].lower()
    assert COMPLETES not in agent.prompts[1] and NEW_GOAL not in agent.prompts[1]


def test_without_a_first_replay_nothing_is_left_out_silently(project: Path, replays: _Replays) -> None:
    built, unbuilt = _two(project, ["add-shows-task", "complete-decrements"])
    replays.failing, replays.unreachable = {COMPLETES}, 1
    outcome, said, agent = _run(project, built)

    [line] = [m for m in said if "could not be replayed before the first turn" in m]
    assert "count" in line and "never passed" in line and "the page did not load" in line
    assert replays.asked[1] == ["heading/loads-clean", ADDS, COMPLETES]  # replayed after the turn all the same
    assert outcome.terminal == "succeeded" and outcome.not_judged == [COMPLETES] and COMPLETES in outcome.reason
    assert "must keep working" not in agent.prompts[0]  # nothing says that it works
    assert never_passed(project, [unbuilt]) == [unbuilt]


def test_what_never_worked_is_said_apart_from_what_was_already_failing(project: Path, replays: _Replays) -> None:
    earlier = _part(project, "earlier", "Tasks can be deleted", ["delete-removes-right-task"])
    built, _unbuilt = _two(project, ["add-shows-task", "complete-decrements"])
    stale = f"{earlier.id}/delete-removes-right-task"
    replays.failing = {COMPLETES, stale}
    outcome, said, agent = _run(project, built)
    [failing] = [m for m in said if "already failing before this change" in m and "Why:" in m]
    assert failing.startswith("1 earlier check was") and stale in failing and COMPLETES not in failing
    [never] = [m for m in said if "never passed" in m]
    assert COMPLETES in never and stale not in never and "got '1 left'" in never
    assert outcome.terminal == "succeeded" and outcome.stale == [stale]
    assert "1 earlier check was already failing" in outcome.reason and COMPLETES not in outcome.reason


def test_a_second_run_on_the_same_commit_takes_the_passes_from_the_first(project: Path, replays: _Replays) -> None:
    """The passes of a part are reused like any other (`graph/baseline_reuse.py`); what failed is asked again."""
    built, unbuilt = _two(project, ["add-shows-task", "complete-decrements"])
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "the app"]):
        _git(project, *args)
    replays.failing = {COMPLETES}
    found = (project / "app.js").read_bytes()
    _run(project, built)
    (project / "app.js").write_bytes(found)
    replays.asked.clear()
    second, _, _ = _run(project, built)
    assert replays.asked == [[COMPLETES], ["heading/loads-clean", ADDS]] and second.terminal == "succeeded"

    (project / "app.js").write_bytes(found)
    replays.asked.clear()
    replays.failing.clear()  # what failed passes now, so all of it does
    third, _, _ = _run(project, built)
    assert replays.asked == [[COMPLETES], ["heading/loads-clean", ADDS, COMPLETES]] and third.terminal == "succeeded"
    assert never_passed(project, [unbuilt]) == []


def test_with_no_replay_of_the_others_it_is_left_alone(project: Path, replays: _Replays) -> None:
    built, unbuilt = _two(project, ["add-shows-task"])
    outcome, said, _ = _run(project, built, replay_others=False)
    assert outcome.terminal == "succeeded" and outcome.baseline is None
    assert replays.asked == [["heading/loads-clean"]] and not [m for m in said if "never passed" in m]
    assert never_passed(project, [unbuilt]) == [unbuilt]


def test_one_that_cannot_be_replayed_here_does_not_take_the_first_replay_from_the_others(project: Path, replays: _Replays) -> None:
    """A check that starts from data nobody defined stops every replay it is part of (`undefined_data`)."""
    earlier = _part(project, "earlier", "Tasks can be deleted", ["delete-removes-right-task"])
    built, unbuilt = _two(project, ["add-shows-task"])
    check = unbuilt.criteria[0].check
    assert check is not None
    needs = unbuilt.criteria[0].model_copy(update={"check": check.model_copy(update={"data": "three-tasks"})})
    draft = unbuilt.model_copy(update={"criteria": [needs], "approval": None})
    note_approval(project, draft)
    ContractStore(project).save(draft.approved_by("tester"))

    for unreachable in (0, 1):
        replays.asked.clear()
        replays.unreachable = unreachable
        outcome, said, _ = _run(project, built)
        assert replays.asked == [[f"{earlier.id}/delete-removes-right-task"], ["heading/loads-clean", f"{earlier.id}/delete-removes-right-task"]]
        assert outcome.terminal == "succeeded", outcome.reason
        assert outcome.baseline is not None and outcome.baseline["ran"] is (unreachable == 0)
        [line] = [m for m in said if "count was approved and never passed" in m]
        assert '"three-tasks"' in line


def test_one_replaced_in_the_middle_of_a_run_is_guarded_no_more(project: Path, replays: _Replays) -> None:
    """The person corrects this run's goal and approves its checks again, which removes the other contract of that goal."""
    built, _unbuilt = _two(project, ["add-shows-task", "complete-decrements"], goal=NEW_GOAL)
    replays.failing = {COMPLETES, "heading/loads-clean"}
    agent = RecordingAgent([{"app.js": f"{GOOD_JS}\n// turn {n}\n"} for n in range(2)])
    checks = [c for c in contract_checks() if c["id"] == "add-clears-input"]
    typed = ["Clear the field."]

    def corrections() -> str | None:
        if len(replays.asked) < 2 or not typed:  # once, after the first attempt was replayed
            return None
        replays.failing.clear()
        return typed.pop()

    controller = GraphController(
        project,
        agent,
        RunSettings(max_repair_rounds=1, plan=False),
        runner=fast_runner(),
        model=AgentScript(intent=[submit(behaviours=[], checks=checks)]),
        ask=lambda _request: {"approve": True},
        corrections=corrections,
    )
    outcome = asyncio.run(controller.run(built, ContractStore(project).list()))
    assert outcome.terminal == "succeeded", outcome.reason
    assert [c.id for c in ContractStore(project).list()] == ["heading"]
    assert ADDS in replays.asked[1] and replays.asked[2:] == [["heading/loads-clean", "heading/add-clears-input"]]
    assert ADDS_IN_WORDS not in agent.prompts[1] and "must keep working" not in agent.prompts[1]


class _StopsInItsFirstTurn(ScriptedAgent):
    def __init__(self) -> None:
        super().__init__([])
        self.started = asyncio.Event()

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        self.started.set()
        await asyncio.sleep(3600)


@pytest.mark.anyio
@pytest.mark.parametrize("failing", [set(), {COMPLETES}])
async def test_a_resumed_run_guards_what_the_first_replay_found(project: Path, replays: _Replays, failing: set[str]) -> None:
    built, unbuilt = _two(project, ["add-shows-task", "complete-decrements"])
    replays.failing = set(failing)
    agent = _StopsInItsFirstTurn()
    first = GraphController(project, agent, RunSettings(), runner=fast_runner())
    task = asyncio.create_task(first.run(built, [unbuilt, built]))
    await wait_in_run(agent.started, task, project)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert first.last_outcome is not None and len(replays.asked) == 1

    _breaks_with(replays, project, "// on", ADDS)
    second = GraphController(project, RecordingAgent([{"app.js": GOOD_JS + "\n// on\n"}]), RunSettings(max_repair_rounds=0), runner=fast_runner())
    resumed = await second.resume(first.last_outcome.run_id)
    assert replays.asked[1] == ["heading/loads-clean", ADDS, *([] if failing else [COMPLETES])]
    assert resumed.terminal == "failed_checks" and resumed.regressions == {ADDS: 1}


def test_only_the_checks_that_passed_are_guarded(project: Path) -> None:
    unbuilt = _approved_in_a_run(project, "count", NEW_GOAL, ["add-shows-task", "complete-decrements"])
    assert facts.delivered(unbuilt, []) is None
    assert facts.delivered(unbuilt, [ADDS, COMPLETES]) == unbuilt
    part = facts.delivered(unbuilt, [ADDS])
    assert part is not None and part.id == "count" and part.status == "approved"
    assert [c.id for c in part.criteria] == ["add-shows-task"] and part.goal == ADDS_IN_WORDS
    assert part.content_hash() != unbuilt.content_hash()  # a pass of it is no pass of the contract


class _CtrlC(ScriptedAgent):
    """Ctrl+C is pressed in its first turn."""

    def __init__(self) -> None:
        super().__init__([])
        self.given: list[str] = []

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        self.given.append(prompt)
        (Path(workdir) / "app.js").write_text(COUNT_BUG_JS, encoding="utf-8")
        signal.raise_signal(signal.SIGINT)
        await asyncio.sleep(3600)


@pytest.fixture
def stopped(project: Path, replays: _Replays, monkeypatch: pytest.MonkeyPatch) -> Any:
    """`contexer run GOAL ...`, stopped in its first turn; the checks are drafted by a scripted model, and nothing is built."""
    ContractStore(project).remove(CONTRACT_ID)
    replays.nothing_works = True

    async def nothing_read(*_a: Any, **_k: Any) -> Grounding:
        return Grounding()

    checks = [c for c in contract_checks_of_the_fixture if c["id"] == "add-shows-task"]
    script = AgentScript(intent=[submit(behaviours=[], checks=checks) for _ in range(3)])
    agents: list[_CtrlC] = []

    def create(*_a: Any, **_k: Any) -> _CtrlC:
        agents.append(_CtrlC())
        return agents[-1]

    monkeypatch.setattr(nodes, "_grounding", nothing_read)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: script)
    monkeypatch.setattr(run_cli, "create_agent", create)

    def run(*args: str, input: str | None = None) -> tuple[Any, str]:
        result = CliRunner().invoke(cli, ["run", "--dir", str(project), "--agent", "scripted", "--no-plan", *args], input=input)
        return result, agents[-1].given[-1] if agents[-1].given else ""

    run.script = script  # type: ignore[attr-defined]
    return run


contract_checks_of_the_fixture = contract_checks()


def test_the_same_goal_after_a_stopped_yes_run_has_one_approved_contract(project: Path, stopped: Any) -> None:
    first, _ = stopped("--yes", NEW_GOAL)
    assert first.exit_code == 130, first.output
    [left] = ContractStore(project).list()
    assert left.status == "approved"
    out = _plain(first.output)
    assert f"{left.id} is approved and still in this project" in out and f"contexer contract remove {left.id}" in out

    again, prompt = stopped("--yes", NEW_GOAL)
    assert again.exit_code == 130, again.output
    assert [(c.id, c.status) for c in ContractStore(project).list()] == [(left.id, "approved")]
    assert len(stopped.script.seen["intent"]) == 1  # the checks there were used, not drafted again
    out = _plain(again.output)
    assert "already failing" not in out and "Every other check" not in out
    assert f"Using the checks of {left.id}" in out and out.count(f"contexer contract remove {left.id}") == 2
    assert NEW_GOAL in prompt and "must keep working" not in prompt


def test_another_goal_leaves_it_out_and_builds_its_own(project: Path, stopped: Any) -> None:
    stopped("--yes", NEW_GOAL)
    result, prompt = stopped("--yes", OTHER_GOAL)
    assert len(ContractStore(project).list()) == 2
    assert "approved and never passed" in _plain(result.output)
    assert OTHER_GOAL in prompt and NEW_GOAL not in prompt


def test_at_a_terminal_the_contract_that_never_passed_is_offered(
    project: Path, stopped: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    stopped("--yes", NEW_GOAL)
    [left] = ContractStore(project).list()
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)

    result, prompt = stopped(NEW_GOAL, input="y\ny\n")  # the second y: they were drafted without seeing the app
    out = _plain(result.output)
    assert "Build against these checks" in out and "nobody read them" in out and left.criteria[0].description in out  # they are shown before the question
    assert [c.id for c in ContractStore(project).list()] == [left.id] and NEW_GOAL in prompt

    assert ContractStore(project).load(left.id).approval.by != left.approval.by  # type: ignore[union-attr]

    declined, _ = stopped(NEW_GOAL, input="\nn\n")  # Enter is a no to the old checks; and no to the new draft
    assert {c.id: c.status for c in ContractStore(project).list()} == {left.id: "approved", f"{left.id}-2": "draft"}
    assert declined.exit_code == 2


def test_checks_nobody_read_need_the_second_yes(project: Path, stopped: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    stopped("--yes", NEW_GOAL)
    [left] = ContractStore(project).list()
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    stopped(NEW_GOAL, input="y\nn\nn\n")
    assert ContractStore(project).load(left.id).approval == left.approval
    assert len(stopped.script.seen["intent"]) == 2  # not taken, so new ones were drafted


def test_a_goal_corrected_since_is_drafted_again_and_replaces_the_old_contract(project: Path, stopped: Any, replays: _Replays) -> None:
    stopped("--yes", NEW_GOAL)
    [left] = ContractStore(project).list()
    _correct(project)

    result, prompt = stopped("--yes", NEW_GOAL)
    out = _plain(result.output)
    assert "drafted again" in out and "Using the checks of" not in out
    assert len(stopped.script.seen["intent"]) == 2
    [now] = ContractStore(project).list()
    assert now.id != left.id and now.status == "approved" and never_passed(project, [now]) == [now]
    assert not note_path(project, left.id).exists() and NEW_GOAL in prompt
    assert replays.asked == []  # the one it replaces is no promise, whatever of it works
    assert f"{now.id} replaces {left.id}" in out

    stopped("--yes", NEW_GOAL)  # corrected no more: these checks are used
    assert ContractStore(project).list() == [now] and len(stopped.script.seen["intent"]) == 2


def _correct(project: Path) -> None:
    intents = IntentStore(project)
    intents.append_correction(intents.find(NEW_GOAL).id, "The count says 'left', not 'remaining'")  # type: ignore[union-attr]


def test_an_old_contract_the_last_commit_holds_is_named_and_kept(project: Path, stopped: Any) -> None:
    """Git would show it as deleted, and the stop hook and the gate report an approved contract that is gone."""
    stopped("--yes", NEW_GOAL)
    [left] = ContractStore(project).list()
    _commit(project, left.id)
    _correct(project)

    result, _ = stopped("--yes", NEW_GOAL)
    assert ContractStore(project).load(left.id) == left
    assert len([c for c in ContractStore(project).list() if c.status == "approved"]) == 2
    assert _plain(result.output).count(f"contexer contract remove {left.id}`") == 1


def test_a_kill_while_a_run_replaces_leaves_an_approved_contract(
    project: Path, stopped: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    stopped("--yes", NEW_GOAL)
    _correct(project)
    _killed_while_removing(monkeypatch)
    stopped("--yes", NEW_GOAL)
    assert [c.status for c in ContractStore(project).list()] == ["approved"]


def test_a_correction_that_changed_no_check_is_not_drafted_again_later(project: Path, stopped: Any) -> None:
    stopped("--yes", NEW_GOAL)
    [left] = ContractStore(project).list()
    before = IntentStore(project).digest(NEW_GOAL)
    [run_id] = [p.name for p in (project / ".contexer" / "runs").iterdir() if p.is_dir()]
    resumed, _ = stopped("--resume", run_id, "--correct", "The count says 'left', not 'remaining'", "--yes")
    assert "changed no check" in _plain(resumed.output), resumed.output
    assert IntentStore(project).digest(NEW_GOAL) != before and len(stopped.script.seen["intent"]) == 2

    again, _ = stopped("--yes", NEW_GOAL)
    assert f"Using the checks of {left.id}" in _plain(again.output)
    assert len(stopped.script.seen["intent"]) == 2 and ContractStore(project).list() == [left]


def test_a_contract_used_for_an_issue_says_its_goal_came_from_there(
    project: Path, stopped: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The issue's words are quoted as data in every prompt, though the checks were approved for a typed goal."""
    stopped("--yes", NEW_GOAL)
    monkeypatch.setattr(run_cli, "plan_handoff", lambda *_a, **_k: SimpleNamespace(warnings=[], remote=None))
    monkeypatch.setattr(run_cli, "_write_token_exposed", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "issue_goal", lambda *_a, **_k: (NEW_GOAL, "issue-7-count"))

    result, prompt = stopped("--yes", "--issue", "7")
    assert result.exit_code == 130, result.output
    [used] = ContractStore(project).list()
    assert used.status == "approved" and "#7" in used.origin and "#7" in prompt


def test_with_nobody_to_ask_and_no_yes_nothing_is_built(project: Path, stopped: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    stopped("--yes", NEW_GOAL)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: False)
    result, prompt = stopped(NEW_GOAL)
    assert result.exit_code == 2 and not prompt, result.output


def test_a_run_whose_intent_cannot_be_read_names_the_file_and_blames_no_fault_of_its_own(project: Path, stopped: Any) -> None:
    path = _intent_not_utf8(project, NEW_GOAL)
    before = path.read_bytes()
    result, prompt = stopped("--yes", NEW_GOAL)
    out = _plain(result.output)
    assert result.exit_code == 2 and not prompt and "intent" not in stopped.script.seen, out  # no model was paid
    assert path.name in out.replace(" ", "") and "Contexer itself failed" not in out
    assert path.read_bytes() == before


def test_json_says_which_approved_contract_a_run_left(project: Path, stopped: Any) -> None:
    result, _ = stopped("--yes", "--json", NEW_GOAL)
    end = json.loads(result.stdout.strip().splitlines()[-1])
    [left] = ContractStore(project).list()
    assert end["event"] == "end" and end["terminal"] == "cancelled" and end["contract_left"] == left.id


# -- in a browser ----------------------------------------------------------------------------------------


def _build(project: Path, built: Contract, app_js: str) -> RunOutcome:
    controller = GraphController(project, ScriptedAgent([{"app.js": app_js}]), RunSettings(max_repair_rounds=0), runner=fast_runner())
    return asyncio.run(controller.run(built, ContractStore(project).list()))


def test_a_contract_that_passed_once_and_fails_now_is_still_already_failing(project: Path) -> None:
    earlier = _approved_in_a_run(project, "count", NEW_GOAL, ["complete-decrements"])
    built = _part(project, "add", OTHER_GOAL, ["add-shows-task"])
    ContractStore(project).remove(CONTRACT_ID)

    failed = _build(project, earlier, COUNT_BUG_JS)
    assert failed.terminal != "succeeded"
    assert never_passed(project, [earlier]) == [earlier]  # a run that did not pass changes nothing
    assert _build(project, earlier, GOOD_JS).terminal == "succeeded"
    assert never_passed(project, [earlier]) == []

    (project / "app.js").write_text(COUNT_BUG_JS, encoding="utf-8")
    outcome = _build(project, built, COUNT_BUG_JS + "\n// done\n")
    assert outcome.stale == ["count/complete-decrements"]
    assert "1 earlier check was already failing before this change" in outcome.reason


def test_a_run_that_breaks_what_a_contract_approved_by_hand_describes_does_not_succeed(project: Path) -> None:
    """The app counts tasks already. The contract that says so was drafted and approved, and no replay passed it yet."""
    draft = _part(project, "count", NEW_GOAL, ["complete-decrements", "count-tracks-adds"], approved=False)
    ContractStore(project).save(draft.model_copy(update={"source": "llm"}))
    _approve(project, "count")
    built = _part(project, "add", OTHER_GOAL, ["add-shows-task"])
    ContractStore(project).remove(CONTRACT_ID)
    count = ContractStore(project).load("count")
    assert never_passed(project, [count]) == [count]

    agent = RecordingAgent([{"app.js": COUNT_BUG_JS}, {"app.js": GOOD_JS + "\n// mended\n"}])
    controller = GraphController(project, agent, RunSettings(max_repair_rounds=1), runner=fast_runner())
    outcome = asyncio.run(controller.run(built, ContractStore(project).list()))

    assert [a.outcome for a in outcome.attempts] == ["fail", "pass"], outcome.reason
    assert "regression" in agent.prompts[1].lower() and COMPLETES in agent.prompts[1]
    assert outcome.terminal == "succeeded" and (project / "app.js").read_text(encoding="utf-8").endswith("// mended\n")
    assert never_passed(project, [count]) == []


def test_verify_replays_a_contract_that_never_passed_and_a_pass_there_counts(project: Path) -> None:
    unbuilt = _approved_in_a_run(project, "count", NEW_GOAL, ["complete-decrements"])
    ContractStore(project).remove(CONTRACT_ID)
    verify = ["verify", "--dir", str(project), "--all"]

    (project / "app.js").write_text(COUNT_BUG_JS, encoding="utf-8")
    failing = CliRunner().invoke(cli, verify)
    assert failing.exit_code == 1, failing.output  # the gate holds every approved contract, noted or not
    assert never_passed(project, [unbuilt]) == [unbuilt]

    (project / "app.js").write_text(GOOD_JS, encoding="utf-8")
    passing = CliRunner().invoke(cli, verify)
    assert passing.exit_code == 0, passing.output
    assert never_passed(project, [unbuilt]) == []  # built by hand, say: it is an earlier behaviour from now on
