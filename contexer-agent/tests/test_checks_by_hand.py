"""The contract that docs/usage.md shows for somebody without a model works as it stands (#542).

It is read out of the page, not copied here, so the page cannot go on showing one that does not load or does not pass.
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import doctor_cli, gate_cli, run_cli, test_cli
from contexer.contract.models import Contract
from contexer.demo import create_demo_project

ROOT = Path(__file__).resolve().parents[2]
USAGE = ROOT / "contexer-agent" / "docs" / "usage.md"
HEADING = "### Write the checks yourself"


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


def _run(*args: str) -> Any:
    return CliRunner().invoke(cli, list(args), env={"COLUMNS": "300"})


@pytest.fixture(scope="module")
def section() -> str:
    text = USAGE.read_text(encoding="utf-8")
    assert text.count(f"\n{HEADING}\n") == 1
    return re.split(r"\n#{2,3} ", text.split(f"\n{HEADING}\n")[1])[0]


def _block(section: str, language: str) -> str:
    [block] = re.findall(rf"```{language}\n(.*?)```", section, re.DOTALL)
    return block


@pytest.fixture
def written(section: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The demo's folder with the example saved where the page says, by somebody who stands in that folder."""
    project = create_demo_project(tmp_path / "contexer-demo")
    [where] = set(re.findall(r"`(\.contexer/contracts/[\w-]+\.json)`", section))
    (project / where).write_text(_block(section, "json"), encoding="utf-8")
    monkeypatch.chdir(project)
    return project / where


def test_the_example_is_small_and_has_what_a_contract_needs(section: str) -> None:
    contract = Contract.model_validate(json.loads(_block(section, "json")))
    assert contract.goal and len(contract.criteria) == 2 and all(c.check and c.check.steps and c.check.expect for c in contract.criteria)
    assert contract.approval is None  # it is the reader's to approve


def test_the_commands_of_the_page_approve_and_prove_it(section: str, written: Path) -> None:
    commands = [shlex.split(line, comments=True) for line in _block(section, "bash").splitlines()]
    assert [command[:3] for command in commands][-2:] == [["contexer", "contract", "approve"], ["contexer", "verify", "--contract"]]
    for command in commands:
        result = _run(*command[1:])
        assert result.exit_code == 0, result.output
        assert "flag:" not in result.output  # an example that Contexer itself doubts is none
    [verdict] = re.findall(r"`(PASS: [^`]+)`", section)
    assert verdict in _plain(result.output)


def test_a_check_of_the_example_can_fail(written: Path) -> None:
    """The page says to change "1 left" and to see it fail: a check that cannot is no proof."""
    text = written.read_text(encoding="utf-8")
    assert text.count("1 left") == 1
    written.write_text(text.replace("1 left", "2 left"), encoding="utf-8")
    assert _run("contract", "approve", written.stem).exit_code == 0
    result = _run("verify", "--contract", written.stem)
    assert result.exit_code == 1 and '"1 left"' in result.output


def test_the_section_links_the_list_of_steps_and_expectations(section: str) -> None:
    [anchor] = set(re.findall(r"\]\(architecture\.md#([\w-]+)\)", section))
    text = (USAGE.parent / "architecture.md").read_text(encoding="utf-8")
    [heading] = [line for line in re.findall(r"^#+ (.+)$", text, re.MULTILINE) if _slug(line) == anchor]
    listed = text.split(heading)[1]
    assert "**Steps**" in listed and "**Expectations**" in listed


def _slug(heading: str) -> str:
    return re.sub(r"[^\w -]", "", heading.lower()).replace(" ", "-")


def test_doctor_and_run_name_the_section_where_no_model_is(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, section: str) -> None:
    by_hand = getattr(test_cli, "CHECKS_BY_HAND", "")
    address = urlsplit(by_hand)
    assert address.path.endswith("/blob/main/" + USAGE.relative_to(ROOT).as_posix()) and address.fragment == _slug(HEADING.lstrip("# "))
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    (tmp_path / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")
    drafting = next(f for f in doctor_cli.environment_findings() if f.area == "Drafting model")
    assert by_hand in f"{drafting.detail} {drafting.fix}"
    refused = _run("run", "The page says hi", "--dir", str(tmp_path))
    assert refused.exit_code == 2 and by_hand in _plain(refused.output), refused.output


@pytest.mark.parametrize("readme, link", [("README.md", "contexer-agent/docs/guide.md"), ("contexer-agent/README.md", "docs/guide.md")])
def test_both_readmes_link_the_guide_for_somebody_new(readme: str, link: str) -> None:
    text = (ROOT / readme).read_text(encoding="utf-8")
    assert f"]({link})" in text and (ROOT / readme).parent.joinpath(link).is_file()
