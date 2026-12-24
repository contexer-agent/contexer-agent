"""Checks drafted without seeing the app are not approved like any others.

Seen in a real run started one folder above the app: the app did not start, the checks were drafted from
the goal alone and approved 44 seconds later, and two repair rounds were spent on checks whose first step
named a button the app never had. The approval now says first that the app was not seen, asks a second time
before it approves, and `--yes` records that the checks were approved without the app.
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
from contexer.cli import run_approval, run_cli
from contexer.cli.run_approval import APPROVE_QUESTION, UNSEEN_QUESTION
from contexer.contract import ContractStore
from contexer.contract.store import AUTOMATIC_APPROVAL, AUTOMATIC_APPROVAL_UNSEEN, approved_automatically
from contexer.gate.grounding import GOAL_ALONE
from tests.fakes import AgentScript, submit
from tests.loop_helpers import FIXTURE, GOAL, contract_checks


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


NO_APP = "No app could be started here (Don't know how to start 'above-the-app'), so these checks were drafted from the goal alone."


def _request(drafted_from: list[str] | None, no_app: str = "") -> dict[str, Any]:
    return {
        "kind": "approve",
        "contract_id": "todo",
        "checks": ["[add] A task can be added (check)", '    do:     click button "Add"', '    expect: text "Buy milk" is visible'],
        "no_app": no_app,
        "drafted_from": drafted_from,
    }


def _ask(monkeypatch: pytest.MonkeyPatch, request: dict[str, Any], typed: list[str], *, yes: bool = False) -> tuple[dict[str, Any], str, list[str]]:
    """Put ``request`` to a person who types ``typed``: the answer, what was shown, and the questions asked."""
    answers = iter(typed)
    asked: list[str] = []

    def prompt(question: str, **_kwargs: Any) -> str:
        asked.append(question)
        return next(answers)

    monkeypatch.setattr(run_approval.typer, "prompt", prompt)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    out = io.StringIO()
    activity = type("Activity", (), {"stop": lambda self: None})()
    answer = run_cli._asker(Console(file=out, width=300, color_system=None), activity, yes)(request)
    return answer, _plain(out.getvalue()), asked


# -- the question is asked twice ---------------------------------------------------------------------


def test_approving_a_blind_draft_asks_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    answer, shown, asked = _ask(monkeypatch, _request([], NO_APP), ["y", "y"])
    assert asked == [APPROVE_QUESTION, UNSEEN_QUESTION]
    assert "without seeing the app" in UNSEEN_QUESTION
    assert answer == {"approve": True}
    # Said first: before the checks, with why no app was read.
    assert shown.index(GOAL_ALONE) < shown.index(NO_APP) < shown.index("A task can be added")


@pytest.mark.parametrize("second", ["n", "", "x", "sure thing"])
def test_only_a_second_yes_approves_a_blind_draft(monkeypatch: pytest.MonkeyPatch, second: str) -> None:
    answer, shown, asked = _ask(monkeypatch, _request([]), ["y", second])
    assert asked == [APPROVE_QUESTION, UNSEEN_QUESTION]
    assert answer == {"approve": False}
    assert "Not approved" in shown


def test_a_no_to_a_blind_draft_is_not_asked_about_again(monkeypatch: pytest.MonkeyPatch) -> None:
    answer, _shown, asked = _ask(monkeypatch, _request([]), ["n"])
    assert asked == [APPROVE_QUESTION] and answer == {"approve": False}


@pytest.mark.parametrize("pages", [["/", "/archive.html"], None], ids=["grounded", "not-drafted-in-this-run"])
def test_a_draft_that_saw_the_app_is_asked_about_once(monkeypatch: pytest.MonkeyPatch, pages: list[str] | None) -> None:
    answer, shown, asked = _ask(monkeypatch, _request(pages), ["y"])
    assert asked == [APPROVE_QUESTION] and answer == {"approve": True}
    assert GOAL_ALONE not in shown


@pytest.mark.parametrize(
    ("by", "questions", "unread"),
    [
        (AUTOMATIC_APPROVAL_UNSEEN, [APPROVE_QUESTION, UNSEEN_QUESTION], True),
        (AUTOMATIC_APPROVAL, [APPROVE_QUESTION], True),
        ("Ada Lovelace", [APPROVE_QUESTION], False),
    ],
    ids=["--yes, app not seen", "--yes", "a person"],
)
def test_a_resume_asks_about_the_checks_as_what_the_first_approval_was(
    monkeypatch: pytest.MonkeyPatch, by: str, questions: list[str], unread: bool
) -> None:
    """`contexer run --resume RUN --pr`: a yes to checks that only --yes had approved is the first anybody gives (#371)."""
    request = {**_request(None), "again": True, "approved_by": by}
    answer, shown, asked = _ask(monkeypatch, request, ["y"] * len(questions))
    assert asked == questions and answer == {"approve": True}
    assert ("nobody read them. With yes you approve them, in your name" in shown) is unread

    answer, shown, asked = _ask(monkeypatch, request, [], yes=True)
    assert asked == [] and answer["by"] == (AUTOMATIC_APPROVAL_UNSEEN if by == AUTOMATIC_APPROVAL_UNSEEN else AUTOMATIC_APPROVAL)
    assert "in your name" not in shown


def test_a_resume_that_asks_again_offers_no_change_to_the_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """The run was built against them: an edit there was put back, a sentence ended the resume, and both were offered."""
    offers = ("edit the checks in your editor", "or type what to change")
    first = _ask(monkeypatch, _request(None), ["n"])[1]
    assert all(offer in first for offer in offers)

    monkeypatch.setattr(run_cli, "_edit_contract", lambda *_a: pytest.fail("the editor was opened"))
    answer, shown, asked = _ask(monkeypatch, {**_request(None), "again": True}, ["e", "show the date too", "n"])
    assert not any(offer in shown for offer in offers)
    assert shown.count("--correct") == 2  # each time: what changes them
    assert asked == [APPROVE_QUESTION] * 3 and answer == {"approve": False}


# -- --yes: nobody is asked, and what is recorded says the app was not seen --------------------------


def test_yes_records_a_blind_draft_as_approved_without_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    answer, shown, asked = _ask(monkeypatch, _request([], NO_APP), [], yes=True)
    assert asked == []
    assert answer == {"approve": True, "by": AUTOMATIC_APPROVAL_UNSEEN}
    assert "without seeing the app" in AUTOMATIC_APPROVAL_UNSEEN and "not reviewed by a person" in AUTOMATIC_APPROVAL_UNSEEN
    assert GOAL_ALONE in shown  # still said, for whoever reads the log

    answer, _shown, _asked = _ask(monkeypatch, _request(["/"]), [], yes=True)
    assert answer == {"approve": True, "by": AUTOMATIC_APPROVAL}


def test_both_records_of_yes_hold_a_pull_request_back() -> None:
    assert approved_automatically(AUTOMATIC_APPROVAL) and approved_automatically(AUTOMATIC_APPROVAL_UNSEEN)
    assert not approved_automatically("Ada Lovelace") and not approved_automatically("")


# -- the commands ------------------------------------------------------------------------------------


@pytest.fixture
def empty(tmp_path: Path) -> Path:
    project = tmp_path / "above-the-app"
    project.mkdir()
    (project / "notes.txt").write_text("the app is one folder down\n", encoding="utf-8")
    return project


def _the_app(tmp_path: Path) -> str:
    """One coding turn that writes the todo app, so the run has something to prove after the approval."""
    files = {name: (FIXTURE / "app" / name).read_text(encoding="utf-8") for name in ("index.html", "app.js", "style.css")}
    path = tmp_path / "turns.json"
    path.write_text(json.dumps([files]), encoding="utf-8")
    return str(path)


def _run(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *args: str, input: str | None = None) -> Any:
    model = AgentScript(intent=[submit(behaviours=["Tasks can be added"], checks=contract_checks())] * 3)
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: model)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)
    return CliRunner().invoke(cli, ["run", "--dir", str(project), "--agent", "scripted", GOAL, "--model", _the_app(tmp_path), *args], input=input)


def _only(project: Path) -> Any:
    [stored] = ContractStore(project).list()
    return stored


def test_a_run_with_no_app_says_so_first_and_a_no_to_the_second_question_approves_nothing(
    empty: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _run(empty, tmp_path, monkeypatch, input="y\nn\n")
    out = _plain(result.output)

    assert result.exit_code == 2, result.output
    first = contract_checks()[0]["description"]
    assert out.index("Drafted from the goal alone") < out.index("No app could be started here") < out.index(first)
    assert out.index(APPROVE_QUESTION) < out.index(UNSEEN_QUESTION)
    assert _only(empty).status == "draft"
    assert not (empty / "app.js").exists()  # no coding turn was spent on checks nobody approved


def test_a_run_with_no_app_and_yes_records_that_the_checks_were_approved_without_the_app(
    empty: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _run(empty, tmp_path, monkeypatch, "--yes")
    assert UNSEEN_QUESTION not in _plain(result.output)
    assert _only(empty).approval.by == AUTOMATIC_APPROVAL_UNSEEN, result.output


def test_a_run_with_no_model_of_its_own_asks_twice_too(empty: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    criteria = [{"id": c["id"], "description": c["description"], "check": c["check"]} for c in contract_checks()]
    reply = json.dumps({"summary": "todo", "acceptance_criteria": criteria})
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: fake_llm(reply))
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)

    result = CliRunner().invoke(cli, ["run", "--dir", str(empty), "--agent", "scripted", GOAL, "--model", _the_app(tmp_path)], input="y\nn\n")
    out = _plain(result.output)

    assert result.exit_code == 2, result.output
    assert out.index("Drafted from the goal alone") < out.index("Definition of done")
    assert out.index(APPROVE_QUESTION) < out.index(UNSEEN_QUESTION)
    assert _only(empty).status == "draft"
