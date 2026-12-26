"""What a draft is given of the app: the part of a long page the goal is about, and the app's own starting data (#351).

Seen live: the outline of a page was cut at 4,000 characters from its start, and the two loans the goal was about came
after that. And the rows a project's reset command puts in were shown to one of the two drafters only. The checks then
named loans and medicines nobody had.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import HumanMessage
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import gate_cli, run_cli
from contexer.contract.lint import check_flags
from contexer.gate.grounding import DRAFT_PAGE_CHARS, names_the_goal_uses, page_for_goal
from contexer.observer.playwright import UI_SNAPSHOT_MAX_CHARS, PlaywrightObserver
from contexer.verification.checks import Check, masking
from tests import loan_page
from tests.fakes import AgentScript, submit
from tests.loan_page import CAR, GOAL, SEED, STUDENT

DRAFT = [
    loan_page.check(
        "crit-1", "The loans are listed", [{"action": "goto", "value": "/"}], [loan_page.shows("Car loan"), loan_page.shows(CAR[1])]
    )
]


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


@pytest.fixture
def loans(tmp_path: Path) -> Path:
    return loan_page.project(tmp_path / "loans")


def _reply() -> str:
    return json.dumps({"summary": "loans", "acceptance_criteria": DRAFT})


# -- the three commands ------------------------------------------------------------------------------


def _holds_the_app(prompt: str) -> None:
    """Both loans as the page shows them, and the rows the reset command puts in: each inside a block marked as data."""
    for said in (*CAR, *STUDENT, SEED.strip()):
        assert said in prompt, f"{said!r} is not in what the model was given"
        at = prompt.index(said)
        assert prompt.rfind("<untrusted", 0, at) > prompt.rfind("</untrusted>", 0, at), f"{said!r} is not marked as data"


def test_contract_draft_gives_the_model_the_rows_and_the_starting_data(loans: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    llm = fake_llm(_reply())
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: llm)
    result = CliRunner().invoke(cli, ["contract", "draft", GOAL, "--dir", str(loans), "--id", "loans"])
    assert result.exit_code == 0, result.output
    _holds_the_app(llm.prompts[0])


def test_verify_with_a_goal_gives_the_model_the_same(loans: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    llm = fake_llm(_reply())
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: llm)
    CliRunner().invoke(cli, ["verify", GOAL, "--dir", str(loans)])
    _holds_the_app(llm.prompts[0])


@pytest.mark.parametrize("crew", [True, False], ids=["the Intent agent", "no crew model"])
def test_run_gives_the_model_the_same(loans: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any, crew: bool) -> None:
    llm = fake_llm(_reply())
    checks = [{**c, "check": c["check"]} for c in DRAFT]
    model = AgentScript(intent=[submit(behaviours=["The loans are listed"], checks=checks)] * 4)
    turns = tmp_path / "turns.json"
    turns.write_text(json.dumps([{"notes.txt": "x"}]), encoding="utf-8")
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: None if crew else llm)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: model if crew else None)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)

    result = CliRunner().invoke(cli, ["run", "--dir", str(loans), "--agent", "scripted", GOAL, "--model", str(turns)], input="n\n")

    prompt = next(m for m in model.seen["intent"][0] if isinstance(m, HumanMessage)).text if crew else llm.prompts[0]
    assert prompt, result.output
    _holds_the_app(prompt)


def test_a_secret_in_the_starting_data_or_on_the_page_reaches_no_model(loans: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    key = "sk-proj-" + "a1B2c3D4" * 6
    (loans / "seed.sql").write_text(SEED + f"INSERT INTO keys VALUES ('{key}');\n", encoding="utf-8")
    page = (loans / "index.html").read_text(encoding="utf-8").replace("Deferred or grace period", f"Deferred, key {key}")
    (loans / "index.html").write_text(page, encoding="utf-8")
    llm = fake_llm(_reply())
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: llm)
    CliRunner().invoke(cli, ["contract", "draft", GOAL, "--dir", str(loans), "--id", "loans"])
    assert "Student loan" in llm.prompts[0] and "INSERT INTO keys" in llm.prompts[0]
    assert key not in llm.prompts[0] and key[:20] not in llm.prompts[0]


# -- the part of a page a goal is about ---------------------------------------------------------------


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def _read(path: Path) -> Any:
    return await PlaywrightObserver().observe(path.as_uri(), screenshot=False, patient=True)


@pytest.mark.anyio
async def test_only_a_page_that_is_read_for_a_draft_is_kept_whole(loans: Path) -> None:
    whole = await _read(loans / "index.html")
    assert STUDENT[1] in whole.outline and "Your remarks of the adviser" in whole.outline
    assert "outline" not in whole.model_dump()  # it is not written to a run's folder
    for seen in (whole, await PlaywrightObserver().observe((loans / "index.html").as_uri(), screenshot=False)):
        assert len(seen.ui_snapshot) <= UI_SNAPSHOT_MAX_CHARS + 20 and STUDENT[1] not in seen.ui_snapshot
    assert seen.outline == ""


OUTLINE = "\n".join(
    [
        "- navigation:",
        '  - link "Overview":',
        "    - /url: /",
        "- main:",
        '  - heading "Profile settings" [level=1]',
        *(line for n in range(400) for line in (f"  - text: Setting {n}", f'  - textbox "Setting {n}"')),
        '  - heading "Saved loans" [level=2]',
        "  - paragraph: Car loan",
        "  - paragraph: Balance $8,000 | Rate 4.5%",
        "  - paragraph: Student loan",
        "  - paragraph: Balance $20,000 | Rate 6%",
        *(f"  - text: Footer line {n} about something else" for n in range(400)),
    ]
)


def test_the_names_of_a_goal_are_looked_for_on_the_page() -> None:
    assert names_the_goal_uses(GOAL, OUTLINE)[0] == "Saved loans"
    assert "Overview" not in names_the_goal_uses(GOAL, OUTLINE)
    # In the goal's own words, one or many, and never a word every goal has.
    assert names_the_goal_uses("Let me rename a saved loan", OUTLINE) == ["Saved loans"]
    assert names_the_goal_uses("Show the page of it", '- heading "Show"\n- heading "Page"\n- heading "It"') == []


def test_a_long_page_is_cut_around_what_the_goal_names_and_says_so() -> None:
    shown = page_for_goal(OUTLINE, GOAL)
    assert len(shown) <= DRAFT_PAGE_CHARS < len(OUTLINE)
    for said in ('heading "Saved loans"', "Car loan", "Balance $8,000 | Rate 4.5%", "Student loan", "Balance $20,000 | Rate 6%"):
        assert said in shown
    assert re.search(r"\(\d+ lines left out\)", shown)
    assert page_for_goal(OUTLINE[:3000], GOAL) == OUTLINE[:3000]  # a short page is given as it is


def test_a_page_the_goal_names_nothing_of_is_cut_from_its_start() -> None:
    shown = page_for_goal(OUTLINE, "Add a dark theme")
    assert shown.startswith(OUTLINE[:3000]) and "lines left out)" in shown.splitlines()[-1]


def test_a_long_list_of_options_makes_room_for_the_rest_of_the_page() -> None:
    options = [f'    - option "Country {n}"' for n in range(900)]
    options[700] += " [selected]"
    around = OUTLINE.replace("- main:", "\n".join(["- main:", '  - combobox "Country":', *options]), 1)
    shown = page_for_goal(around, f"{GOAL} The country can be Country 512.")
    assert 'option "Country 0"' in shown and 'option "Country 700" [selected]' in shown and 'option "Country 512"' in shown
    assert 'option "Country 300"' not in shown and "Balance $20,000 | Rate 6%" in shown
    short = "\n".join(["- main:", '  - combobox "Country":', *options[:40]])
    assert page_for_goal(short, GOAL) == short  # nothing is dropped from a page there is room for


def test_a_step_on_a_page_that_was_cut_is_not_said_to_name_what_is_not_there() -> None:
    """What was left out may be on the page: a flag that says "on no page the draft read" would be false (#287)."""
    check = Check.model_validate({"steps": [{"action": "fill", "target": {"label": "A setting nobody listed"}, "value": "x"}], "expect": [loan_page.shows("Done")]})
    assert [flag for flag in check_flags(check, seen=OUTLINE, goal=GOAL) if "on no page the draft read" in flag]
    assert not [flag for flag in check_flags(check, seen=page_for_goal(OUTLINE, GOAL), goal=GOAL) if "on no page the draft read" in flag]


def test_a_menu_that_was_shown_with_the_page_before_is_not_shown_again() -> None:
    menu = "- navigation:\n" + "\n".join(f'  - link "Place {n}":\n    - /url: /place/{n}' for n in range(30))
    first, second = f"{menu}\n- main:\n  - heading \"Home\"", f"{menu}\n- main:\n  - heading \"Saved loans\""
    shown = page_for_goal(second, GOAL, shown=[first])
    assert "Place 7" not in shown and 'heading "Saved loans"' in shown and "as on a page above" in shown
    assert page_for_goal(second, GOAL, shown=["- navigation:\n  - link \"Another\""]) == second


@pytest.mark.anyio
async def test_what_is_cut_is_masked_first(loans: Path) -> None:
    secret = "hunter2-" * 3
    page = (loans / "index.html").read_text(encoding="utf-8").replace("<p>Student loan</p>", f"<p>Student loan</p><p>{secret}</p>")
    (loans / "index.html").write_text(page, encoding="utf-8")
    seen = await _read(loans / "index.html")
    with masking([secret]):
        from contexer.verification.checks import mask_here

        masked = seen.masked(mask_here())
    assert secret in seen.outline and secret not in masked.outline and "hunter2" not in page_for_goal(masked.outline, GOAL)
