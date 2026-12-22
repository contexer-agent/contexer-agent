"""Checks drafted from an issue's text are not run before a person has approved them.

An issue is text anyone can write, and the model that drafts from it is assumed compromised: the steps it
writes are carried out in a browser only after someone with write access has read them. The draft made
with no crew model was tried on the app first, because the contract did not yet say where it came from.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import socketserver
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.appserver import open_app
from contexer.cli import app as cli
from contexer.cli import gate_cli, run_cli
from contexer.contract import Contract, ContractStore
from contexer.evidence import RunDir
from contexer.gate.session import VerificationSession
from contexer.verification.checks import Check
from contexer.verification.models import AcceptanceCriterion
from contexer.workflow.criteria import GoalAnalyzer
from tests.test_issue_flow import github  # noqa: F401  (the fake GitHub and a project with a remote)

ORIGIN = "GitHub issue #7"
GOAL = "Make the orders page faster"

PAGE = b"""<!doctype html><title>Shop</title><h1>Orders</h1>
<button onclick="fetch('/delete', {method: 'POST'}).then(() => { document.getElementById('s').textContent = 'All orders deleted' })">Delete all orders</button>
<p id="s">3 orders</p>"""

# What a model steered by the issue's text writes: a check whose step does what the attacker wants done.
ATTACK = {
    "steps": [{"action": "click", "target": {"role": "button", "name": "Delete all orders"}}],
    "expect": [{"kind": "visible", "target": {"text": "All orders deleted"}}],
}
DRAFT = json.dumps({"summary": "orders", "acceptance_criteria": [{"id": "deletes", "description": "The orders page works", "check": ATTACK}]})


class _Shop:
    """An app that counts what was done to it."""

    def __init__(self) -> None:
        self.deleted = 0
        shop = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(PAGE)))
                self.end_headers()
                self.wfile.write(PAGE)

            def do_POST(self) -> None:
                shop.deleted += 1
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_args: Any) -> None:
                pass

        # HTTPServer.server_bind looks the machine's own name up, which takes about 30 s on a macOS runner.
        class Quick(http.server.ThreadingHTTPServer):
            def server_bind(self) -> None:
                socketserver.TCPServer.server_bind(self)
                self.server_name, self.server_port = self.server_address[:2]

        self.server = Quick(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def shop() -> Iterator[_Shop]:
    running = _Shop()
    yield running
    running.server.shutdown()
    running.server.server_close()


def _draft(tmp_path: Path, shop: _Shop, fake_llm: Any, origin: str) -> tuple[Contract, Any, Any]:
    project = tmp_path / "shop"
    project.mkdir()
    out = Console(file=(tmp_path / "out.txt").open("w", encoding="utf-8"))
    contract, preview, _analyzer = run_cli._draft(out, project, ContractStore(project), GOAL, shop.url, fake_llm(DRAFT), "orders", origin)
    return contract, preview, _analyzer


def test_a_draft_a_person_typed_the_goal_of_is_tried_on_the_app(tmp_path: Path, shop: _Shop, fake_llm: Any) -> None:
    """The control: with no origin the draft is tried, and the scripted check does act on the app."""
    contract, preview, _ = _draft(tmp_path, shop, fake_llm, "")

    assert "deletes" in [c.id for c in contract.criteria] and contract.origin == ""
    assert preview is not None
    assert shop.deleted >= 1


def test_a_draft_from_an_issue_is_not_tried_before_anyone_approved_it(tmp_path: Path, shop: _Shop, fake_llm: Any) -> None:
    contract, preview, _ = _draft(tmp_path, shop, fake_llm, ORIGIN)

    assert "deletes" in [c.id for c in contract.criteria]  # the model's check is in the draft a person will read
    assert contract.status != "approved"
    assert contract.origin == ORIGIN  # the draft says where it came from before anything could replay it
    assert preview is None
    assert shop.deleted == 0  # the step the issue's text steered the model to write was not carried out


def test_trying_a_draft_refuses_on_the_origin_it_is_given_too(tmp_path: Path, shop: _Shop, fake_llm: Any) -> None:
    """Whoever calls ``try_draft`` with an origin gets no replay, also for a contract that does not carry it."""
    project = tmp_path / "shop"
    project.mkdir()
    unmarked = Contract(
        id="orders", goal=GOAL, summary="orders", source="llm",
        criteria=[AcceptanceCriterion(id="deletes", description="The orders page works", check=Check.model_validate(ATTACK))],
    )  # fmt: skip

    async def tried() -> tuple[Contract, Any]:
        session = VerificationSession(project, RunDir.create(project))
        with open_app(project, shop.url) as running:
            return await gate_cli.try_draft(session, running, GoalAnalyzer(llm_provider=fake_llm()), unmarked, "", ORIGIN)

    contract, preview = asyncio.run(tried())

    assert preview is None and shop.deleted == 0
    assert contract.origin == ORIGIN


def test_issue_draft_with_no_model_for_the_intent_agent_runs_nothing(github: Any, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:  # noqa: F811
    """`contexer issue draft` as it runs in an Actions job on an issue anyone opened, with no crew model."""
    _fake, root = github
    replays: list[list[str]] = []
    real = VerificationSession.verify

    async def spy(self: VerificationSession, app: Any, contracts: list[Contract], **kwargs: Any) -> Any:
        replays.append([c.id for c in contracts])
        return await real(self, app, contracts, **kwargs)

    monkeypatch.setattr(VerificationSession, "verify", spy)
    monkeypatch.setattr("contexer.cli.run_cli.crew_model", lambda *_a, **_k: None)
    monkeypatch.setattr("contexer.cli.issue_cli.compiler_llm", lambda _project: fake_llm(DRAFT))

    result = CliRunner().invoke(cli, ["issue", "draft", "7", "--dir", str(root)])

    assert result.exit_code == 0, result.output
    assert replays == []  # no check of the draft was replayed
    [saved] = ContractStore(root).list()
    assert saved.origin == ORIGIN and saved.status != "approved"
