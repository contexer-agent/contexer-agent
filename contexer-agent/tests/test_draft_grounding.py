"""Which pages a draft was grounded on: the page a goal names in words is read, and the draft says what was read.

Seen in a live run: the goal said "On the opportunities page, after a search, ...". Only a path in the goal
(``/dashboard/opportunities``) made Contexer read that page, so all eight checks were drafted on the page
after sign-in, which had a link named "Opportunities". And nothing in the output said which pages the draft
had seen, so a grounded draft and a blind one looked the same.

Code decides which link is followed: its name has to be in the goal, it has to stay on the app, and it must
not be one that signs out or deletes. No model picks a page.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import HumanMessage
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli import gate_cli, run_cli
from contexer.controller import RunSettings
from contexer.gate.grounding import MAX_GOAL_PAGES, PageLink, drafted_from, links_in, links_the_goal_names
from contexer.graph import GraphController
from tests.fakes import AgentScript, submit
from tests.loop_helpers import GOOD_JS, RecordingAgent, contract_checks, copy_todo, fast_runner

MEMBERS = Path(__file__).resolve().parents[1] / "bench" / "fixtures" / "members" / "app"
BASE = "http://127.0.0.1:4173"
OPPORTUNITIES = (
    "<!doctype html><title>Opportunities</title><h1>Opportunities</h1>"
    '<label for="q">Search roles</label><input id="q"><button type="button">Open listing</button>'
)


def _plain(text: str) -> str:
    return " ".join(re.sub(r"\x1b\[[0-9;]*m", "", text).split())


def _link(name: str, path: str) -> PageLink:
    return PageLink(name=name, url=f"{BASE}{path}")


# -- which link a goal names: code decides -----------------------------------------------------------


def test_a_link_is_followed_when_its_whole_name_is_in_the_goal() -> None:
    links = [_link("Dashboard", "/dashboard"), _link("Opportunities", "/dashboard/opportunities"), _link("Saved searches", "/saved")]
    goal = "On the opportunities page, after a search, show filter chips"
    assert links_the_goal_names(goal, links, f"{BASE}/dashboard") == ["/dashboard/opportunities"]
    # Every word of the name, next to each other: "saved" alone is not "Saved searches".
    assert links_the_goal_names("Saved jobs can be removed", links, f"{BASE}/") == []
    assert links_the_goal_names("The saved searches page lists each search", links, f"{BASE}/") == ["/saved"]
    # One opportunity or many: the goal's word and the link's differ only in number.
    assert links_the_goal_names("Each opportunity shows its company", links, f"{BASE}/") == ["/dashboard/opportunities"]


def test_small_words_and_the_page_already_read_are_not_followed() -> None:
    links = [_link("The", "/the"), _link("On", "/on"), _link("Page", "/page"), _link("Home", "/"), _link("Dashboard", "/dashboard")]
    goal = "On the home page of the dashboard, show a count"
    assert links_the_goal_names(goal, links, f"{BASE}/dashboard") == ["/"]  # /dashboard is where the browser already is


def test_only_links_on_the_app_itself_are_followed() -> None:
    links = [
        PageLink(name="Opportunities", url="https://elsewhere.example/opportunities"),
        PageLink(name="Opportunities", url="http://127.0.0.1:9999/opportunities"),  # another port is another origin
        PageLink(name="Opportunities", url="mailto:jobs@example.com"),
        PageLink(name="Opportunities", url="javascript:alert(1)"),
    ]
    assert links_the_goal_names("The opportunities page", links, f"{BASE}/") == []


@pytest.mark.parametrize(
    ("name", "path"),
    [("Sign out", "/logout"), ("Account", "/account/sign-out"), ("Delete account", "/account/delete"), ("Log out", "/x"), ("Remove", "/items/3/remove")],
)
def test_a_link_that_signs_out_or_deletes_is_never_followed(name: str, path: str) -> None:
    goal = f"The {name.lower()} link on the account page works, and so does sign out, log out, delete account and remove"
    assert links_the_goal_names(goal, [_link(name, path)], f"{BASE}/") == []


def test_no_more_pages_are_read_than_the_cap_and_the_goal_order_decides() -> None:
    links = [_link(name, f"/{name.lower()}") for name in ("Alpha", "Beta", "Gamma", "Delta", "Epsilon")]
    goal = "The epsilon, delta, gamma, beta and alpha pages each show a title"
    found = links_the_goal_names(goal, links, f"{BASE}/")
    assert found == ["/epsilon", "/delta", "/gamma"] and len(found) == MAX_GOAL_PAGES
    assert links_the_goal_names(goal, links, f"{BASE}/", limit=1) == ["/epsilon"]


def test_a_link_address_is_followed_without_its_query_or_fragment() -> None:
    links = [PageLink(name="Reports", url=f"{BASE}/reports?token=abc123#top")]
    assert links_the_goal_names("The reports page", links, f"{BASE}/") == ["/reports"]


def test_the_links_of_a_page_are_read_with_their_names() -> None:
    html = (
        '<nav><a href="/dashboard/opportunities">  Opportunities\n </a>'
        '<a href="reports.html" aria-label="Quarterly reports"><svg></svg></a>'
        '<a href="/profile"><img alt="Your profile" src="x.png"></a>'
        '<a>no address</a><a href="#top">Top</a></nav>'
    )
    assert links_in(html, f"{BASE}/app/") == [
        PageLink(name="Opportunities", url=f"{BASE}/dashboard/opportunities"),
        PageLink(name="Quarterly reports", url=f"{BASE}/app/reports.html"),
        PageLink(name="Your profile", url=f"{BASE}/profile"),
        PageLink(name="Top", url=f"{BASE}/app/#top"),
    ]


def test_what_a_draft_was_grounded_on_is_one_line() -> None:
    assert drafted_from(["/dashboard (after sign-in)", "/dashboard/opportunities"]) == "Drafted from: /dashboard (after sign-in), /dashboard/opportunities"
    assert "drafted from the goal alone" in drafted_from([]).lower()


# -- a run: the Intent agent is given the page the goal names in words -------------------------------


@pytest.fixture
def members(tmp_path: Path) -> Path:
    target = tmp_path / "members"
    shutil.copytree(MEMBERS, target, ignore=shutil.ignore_patterns("runs"))
    index = target / "index.html"
    index.write_text(
        index.read_text(encoding="utf-8").replace(
            "<header>", '<nav><a href="opportunities.html">Opportunities</a> <a href="login.html?bye=1">Sign out everywhere</a></nav>\n  <header>'
        ),
        encoding="utf-8",
    )
    (target / "opportunities.html").write_text(OPPORTUNITIES, encoding="utf-8")
    return target


@pytest.mark.anyio
async def test_a_goal_that_names_a_page_only_by_its_link_text_is_drafted_against_that_page(members: Path) -> None:
    asked: list[dict[str, Any]] = []
    model = AgentScript(intent=[submit(behaviours=["Opportunities can be searched."], checks=contract_checks())])
    controller = GraphController(
        members,
        RecordingAgent([{}]),
        RunSettings(max_repair_rounds=1),
        runner=fast_runner(),
        model=model,
        ask=lambda request: asked.append(request) or {"approve": False},
    )
    await controller.run_goal("On the opportunities page, after a search, members can open a listing and sign out everywhere")

    task = next(m for m in model.seen["intent"][0] if isinstance(m, HumanMessage)).text
    assert "Dashboard" in task  # the page after sign-in
    assert "/opportunities.html" in task and "Search roles" in task and "Open listing" in task  # and the page the goal names
    marker = task.rfind("<untrusted", 0, task.index("Search roles"))
    assert marker > task.rfind("</untrusted>", 0, task.index("Search roles"))  # as data
    # The approval is told which pages the draft saw; the link that signs out was not followed.
    [request] = asked
    assert request["drafted_from"] == ["/index.html (after sign-in)", "/opportunities.html"]


@pytest.mark.anyio
async def test_a_draft_with_no_app_says_it_was_drafted_from_the_goal_alone(tmp_path: Path) -> None:
    project = tmp_path / "above-the-app"
    project.mkdir()
    (project / "notes.txt").write_text("the app is one folder down\n", encoding="utf-8")
    asked: list[dict[str, Any]] = []
    model = AgentScript(intent=[submit(behaviours=["Tasks can be added"], checks=contract_checks())])
    controller = GraphController(
        project, RecordingAgent([]), RunSettings(), runner=fast_runner(), model=model, ask=lambda request: asked.append(request) or {"approve": False}
    )
    await controller.run_goal("A todo list: add tasks and see how many are left")
    [request] = asked
    assert request["drafted_from"] == []


# -- what the commands print -------------------------------------------------------------------------


def _reply() -> str:
    criteria = [{"id": c["id"], "description": c["description"], "check": c["check"]} for c in contract_checks()]
    return json.dumps({"summary": "todo", "acceptance_criteria": criteria})


def _todo_with_a_link(tmp_path: Path) -> Path:
    project = copy_todo(tmp_path)
    for contract in (project / ".contexer" / "contracts").glob("*.json"):
        contract.unlink()
    index = project / "index.html"
    index.write_text(index.read_text(encoding="utf-8").replace("<body>", '<body>\n<nav><a href="archive.html">Archive</a></nav>', 1), encoding="utf-8")
    (project / "archive.html").write_text("<!doctype html><title>Archive</title><h1>Archived tasks</h1><button>Restore all</button>", encoding="utf-8")
    return project


def test_contract_draft_prints_the_pages_the_draft_was_grounded_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    project = _todo_with_a_link(tmp_path)
    llm = fake_llm(_reply())
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: llm)

    result = CliRunner().invoke(cli, ["contract", "draft", "On the archive page, tasks can be restored", "--dir", str(project), "--id", "archive"])
    out = _plain(result.output)

    assert result.exit_code == 0, result.output
    assert "Drafted from: /, /archive.html" in out
    assert out.index("Drafted from:") < out.index("Definition of done")  # above the checks
    assert "Restore all" in llm.prompts[0]  # and the drafting model was given that page


def test_contract_draft_with_no_app_says_the_draft_is_from_the_goal_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    project = tmp_path / "empty"
    project.mkdir()
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: fake_llm(_reply()))

    result = CliRunner().invoke(cli, ["contract", "draft", "Tasks can be added", "--dir", str(project), "--id", "tasks"])
    out = _plain(result.output)

    assert result.exit_code == 0, result.output
    assert "Drafted from the goal alone" in out and "Drafted from:" not in out
    assert out.index("Drafted from the goal alone") < out.index("Definition of done")


def _turns(tmp_path: Path) -> str:
    path = tmp_path / "turns.json"
    path.write_text(json.dumps([{"app.js": GOOD_JS}]), encoding="utf-8")
    return str(path)


def test_run_prints_the_pages_the_draft_was_grounded_on_above_the_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = _todo_with_a_link(tmp_path)
    model = AgentScript(intent=[submit(behaviours=["Tasks can be restored"], checks=contract_checks())] * 3)
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: model)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)

    goal = "On the archive page, tasks can be restored"
    result = CliRunner().invoke(cli, ["run", "--dir", str(project), "--agent", "scripted", goal, "--model", _turns(tmp_path)], input="n\n")
    out = _plain(result.output)

    assert result.exit_code == 2, result.output
    assert "Drafted from: /, /archive.html" in out
    first = contract_checks()[0]["description"]
    assert out.index("Drafted from:") < out.index(first) < out.index("Approve these checks")


def test_run_with_no_model_of_its_own_prints_them_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_llm: Any) -> None:
    project = _todo_with_a_link(tmp_path)
    monkeypatch.delenv("CONTEXER_ENGINE", raising=False)
    monkeypatch.setattr(run_cli, "compiler_llm", lambda *_a, **_k: fake_llm(_reply()))
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "is_interactive", lambda: True)

    goal = "On the archive page, tasks can be restored"
    result = CliRunner().invoke(cli, ["run", "--dir", str(project), "--agent", "scripted", goal, "--model", _turns(tmp_path)], input="n\n")
    out = _plain(result.output)

    assert "Drafted from: /, /archive.html" in out, result.output
    assert out.index("Drafted from:") < out.index("Definition of done") < out.index("Approve these checks")
