"""A secret is masked before a text is cut, wherever a cut text goes on to be kept, sent or shown.

``test_evidence_masked_first.py`` holds what a check saw. Here: a coding turn's words and errors, what an agent's
tools and prompts quote of the project, the page as a draft reads it, a command's output. Each text is cut in
the middle of a made-up secret, and no part of it (eight characters or more) may be left.
"""

from __future__ import annotations

import dataclasses
import http.server
import json
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from pydantic import BaseModel
from rich.console import Console
from typer.testing import CliRunner

from contexer.agents import claude_code, codex_agent
from contexer.agents.base import AgentTurn, Progress, TurnWatcher, tell
from contexer.agents.opencode_agent import _ToolWatch
from contexer.appserver import RunningApp
from contexer.appserver.reset import starting_data
from contexer.browser.tools import BrowserSession
from contexer.checkpoint.shadow import cut_diff
from contexer.cli import app as cli
from contexer.cli import issue_cli
from contexer.contract import ContractStore
from contexer.controller import RunOutcome, RunSettings
from contexer.crew import AgentSpec, reviewer, run_agent
from contexer.crew.context_sources import MAX_FILE_CHARS
from contexer.crew.diagnoser import Failure, diagnose
from contexer.crew.readtools import project_tools
from contexer.crew.transcript import Masker
from contexer.evidence.rundir import RunDir
from contexer.gate.session import VerificationSession
from contexer.github import handoff
from contexer.graph import GraphController
from contexer.graph.context import RunEvent
from contexer.graph.turn_events import TurnEvents
from contexer.llm import agent_cli
from contexer.observer.network import RateLimits
from contexer.verification import checks
from contexer.verification.checks import Check, CheckResult, masked_first
from contexer.verification.runner import CheckRunner, SignInError
from contexer.workflow.inspector import SOURCE_EXCERPT_MAX_CHARS, RepositoryInspector
from tests.fakes import AgentScript, ScriptedChatModel, calls, submit
from tests.loop_helpers import GOOD_JS, RecordingAgent, contract, copy_todo, fast_runner

pytestmark = pytest.mark.anyio

TOKEN = "made-up-token-0123456789-abcdefgh"
MEMBERS = Path(__file__).resolve().parents[1] / "bench" / "fixtures" / "members" / "app"
PASSWORD = "correct-horse"  # the fixture's own [auth] password, written in its contexer.toml


@pytest.fixture(autouse=True)
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", TOKEN)  # one of the tokens Contexer knows by name


@pytest.fixture
def members(tmp_path: Path) -> Path:
    target = tmp_path / "members"
    shutil.copytree(MEMBERS, target, ignore=shutil.ignore_patterns("runs"))
    return target


def at(cut: int, secret: str = TOKEN, inside: int = 10) -> str:
    """A text whose ``secret`` begins ``inside`` characters before the ``cut``-th."""
    return ("lorem " * (cut // 6 + 1))[: cut - inside - 1] + " " + secret


def left(text: str, secret: str = TOKEN) -> list[str]:
    """The parts of ``secret`` that ``text`` holds: its first characters, or its last."""
    parts = [secret[:n] for n in range(8, len(secret) + 1)] + [secret[-n:] for n in range(8, len(secret))]
    return [part for part in parts if part in text]


# -- the coding agent's turn --------------------------------------------------------------------------


class _Cuts(RecordingAgent):
    """An adapter as the real ones are: it cuts what the agent said, and knows no secret."""

    status = "failed"

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        command = at(100)[:100]
        tell(kwargs["on_progress"], Progress("tool", f"bash {command}", tool="bash", target=command, running=True))
        turn: AgentTurn = await super().run_turn(workdir, prompt, **kwargs)
        return turn.model_copy(
            update={
                "status": self.status,
                "summary": at(4000)[:4000],
                "error": f"no result from it ({at(300)[:300]})" if self.status == "failed" else None,
                "stopped_early": f"its command ran on ({at(200)[:200]})",
                "permission_denials": [f"Bash {at(100)[:100]}"],
            }
        )


class _CutsAndCompletes(_Cuts):
    status = "completed"


@pytest.mark.parametrize("agent", [_Cuts([{}]), _CutsAndCompletes([{"app.js": GOOD_JS + "// a\n"}])], ids=["failed", "completed"])
async def test_no_part_of_a_secret_in_a_turns_words_reaches_what_a_run_keeps_or_shows(tmp_path: Path, agent: _Cuts) -> None:
    project = copy_todo(tmp_path)
    seen: list[RunEvent] = []
    words: list[str] = []
    outcome = await GraphController(
        project, agent, RunSettings(max_repair_rounds=0, review=False, plan=False),
        runner=fast_runner(), on_detail=seen.append, on_event=lambda _kind, message: words.append(message),
    ).run(contract(project))  # fmt: skip
    kept = {path.name: path.read_text(encoding="utf-8") for path in Path(outcome.run_dir).iterdir() if path.suffix in (".json", ".jsonl", ".html")}
    assert {"run.json", "result.json", "report.html", "trace.jsonl"} <= set(kept)
    kept |= {"events": json.dumps([[e.message, e.data] for e in seen]), "words": "\n".join(words), "outcome": outcome.model_dump_json()}
    assert "lorem" in kept["run.json"] and "lorem" in kept["events"]
    assert {name: left(text) for name, text in kept.items() if left(text)} == {}


def _reported(adapter: str, command: str, workdir: Path) -> list[Progress]:
    """What the real adapter reports when its agent runs ``command``."""
    said: list[Progress] = []
    if adapter == "opencode":
        said.append(_ToolWatch(workdir)._call("bash", {"command": command}, True))
    elif adapter == "claude":
        call = {"type": "tool_use", "id": "1", "name": "Bash", "input": {"command": command}}
        claude_code._handle_event({"type": "assistant", "message": {"content": [call]}}, claude_code._StreamState(""), TurnWatcher(said.append))
    else:
        item = {"id": "1", "type": "command_execution", "command": command}
        codex_agent._CodexStream(workdir, "").handle({"type": "item.started", "item": item}, TurnWatcher(said.append))
    return [progress for progress in said if progress.kind == "tool"]


@pytest.mark.parametrize(("adapter", "cut"), [("opencode", 100), ("claude", 400), ("codex", 100)])
def test_no_part_of_a_secret_is_left_where_an_adapter_cuts_a_command(tmp_path: Path, adapter: str, cut: int) -> None:
    [call] = _reported(adapter, at(cut), tmp_path)
    assert left(call.target)  # the adapter knows no secret: it cut this one
    said: list[Any] = []
    ctx: Any = SimpleNamespace(secrets=list, event=lambda *args, **data: said.append([args, data]))
    TurnEvents(ctx, RecordingAgent([{}])).tell(call)
    assert "lorem" in str(said) and left(str(said)) == []


def test_only_the_start_of_a_secret_at_a_cut_is_masked_and_an_ordinary_text_is_left_alone() -> None:
    masker = Masker(["demo-password"], env={})
    long = "lorem " * 20  # as long as what an adapter cuts
    assert masker.cut_text(f"{long}it said demo-pas") == masker.cut_text(f"{long}it said demo-password") == f"{long}it said {checks.MASK}"
    assert masker.cut_text(f"{long}(it said demo-pas); more") == f"{long}(it said {checks.MASK}); more"
    assert masker.cut_text("it said demo-password") == f"it said {checks.MASK}"
    word = Masker(["testing-1234", "test1234"], env={})
    for text in (f"{long}and the latest.", "$ npm test", "the test."):  # a word that ends as a secret begins, and texts nobody cut
        assert word.cut_text(text) == text
    for text in ("the demo page works", "a demonstration", "Done dem", ""):
        assert masker.cut_text(text) == text


# -- an agent of Contexer's own: its tools, its prompt ------------------------------------------------


class Report(BaseModel):
    summary: str


SPEC = AgentSpec(name="tester", system_prompt="You test web apps.", output_schema=Report)


async def test_no_part_of_a_secret_is_left_where_a_tools_answer_is_cut(tmp_path: Path) -> None:
    @tool
    def page() -> str:
        """The page."""
        return at(20_000)

    @tool
    def broken() -> str:
        """Fails."""
        raise ValueError(at(500))

    unreadable = AIMessage(content="", invalid_tool_calls=[{"name": "page", "args": "", "id": "x", "error": at(200), "type": "invalid_tool_call"}])
    model = ScriptedChatModel(calls(("page", {})), calls(("broken", {})), unreadable, submit(summary="ok"))
    result = await run_agent(SPEC, model, [page, broken], "Go.", run_dir=tmp_path)
    assert result.status == "ok" and result.transcript is not None
    answers = [str(message.content) for message in result.messages[3:]]
    assert sum("lorem" in answer for answer in answers) == 3
    assert [left(answer) for answer in answers if left(answer)] == []
    assert left(result.transcript.read_text(encoding="utf-8")) == []


async def test_no_part_of_a_secret_is_left_where_a_line_of_a_file_is_cut(tmp_path: Path) -> None:
    project = tmp_path / "p"
    project.mkdir()
    (project / "a.js").write_text(f"{at(300)} end\n", encoding="utf-8")
    (project / "b.js").write_text(f"NEEDLE {at(153)} {'z' * 300}\n", encoding="utf-8")
    (project / "c.js").write_text(f"{'z' * 1900} NEEDLE {at(92)} {'z' * 300}\n", encoding="utf-8")  # past what a search reads of a line
    model = ScriptedChatModel(
        calls(("read_file", {"path": "a.js"})), calls(("grep", {"pattern": "NEEDLE"})), calls(("grep", {"pattern": "NEED+LE", "regex": True})), submit(summary="ok")
    )
    result = await run_agent(SPEC, model, project_tools(project), "Go.", run_dir=None)
    answers = [str(message.content) for message in result.messages[2:] if message.type == "tool"][:3]
    assert "lorem" in answers[0] and all(answer.count("NEEDLE") == 2 for answer in answers[1:]), answers
    assert [left(answer) for answer in answers] == [[], [], []]


async def test_no_part_of_the_sign_in_password_reaches_an_agent_of_a_run_through_a_file_that_is_cut(members: Path) -> None:
    (members / "AGENTS.md").write_text(at(MAX_FILE_CHARS, PASSWORD), encoding="utf-8")
    good = (members / "app.js").read_text(encoding="utf-8")
    model = AgentScript()
    agent = RecordingAgent([{"app.js": good + "// a\n"}])
    outcome = await GraphController(members, agent, RunSettings(max_repair_rounds=0), runner=fast_runner(), model=model).run(
        ContractStore(members).load("members-basics")
    )
    assert outcome.terminal == "succeeded", outcome.reason
    tasks = [str(message.content) for name in model.seen for sent in model.seen[name] for message in sent[1:]]
    assert any("lorem lorem" in task for task in tasks)
    assert [left(task, PASSWORD) for task in tasks if left(task, PASSWORD)] == []


def test_no_part_of_the_sign_in_password_is_left_where_a_project_file_is_cut(members: Path) -> None:
    (members / "seed.sql").write_text(at(4000, PASSWORD) + " lorem" * 20, encoding="utf-8")
    said = starting_data(members, "sqlite3 app.db < seed.sql")
    assert "lorem" in said and "[cut:" in said and left(said, PASSWORD) == []

    for path in members.iterdir():
        if path.suffix in (".html", ".js"):
            path.unlink()
    (members / "index.html").write_text(at(SOURCE_EXCERPT_MAX_CHARS, PASSWORD) + " lorem" * 20, encoding="utf-8")
    excerpt = RepositoryInspector().inspect(members).source_excerpt
    assert "(truncated)" in excerpt and left(excerpt, PASSWORD) == []


# -- what the project's own commands print, and a diff ------------------------------------------------


def test_no_part_of_a_secret_is_left_where_a_commands_output_or_a_diff_is_cut(tmp_path: Path) -> None:
    printed = "start " + TOKEN + " " + "z" * (1500 - 11)  # the tail that is kept begins inside the token
    (tmp_path / "say.py").write_text(f"print({printed!r})\n", encoding="utf-8")
    diff = "diff --git a/a.js b/a.js\n--- a/a.js\n+++ b/a.js\n+" + at(1000 - 47) + "\n" + "+more\n" * 200
    with checks.masking([]):
        ran = reviewer._run(tmp_path, "test", "say", [sys.executable, "say.py"], 30.0)
        shown = cut_diff(diff, 1000, "a.js")
        plain = cut_diff(at(1000) + "more " * 10, 1000)
    assert ran.status == "passed" and "zzz" in ran.output_tail and left(ran.output_tail) == []
    assert "lorem" in shown and left(shown) == []
    assert "lorem" in plain and left(plain) == []


async def test_a_run_masks_what_a_command_printed_before_it_keeps_the_end_of_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = copy_todo(tmp_path)
    printed = "start " + TOKEN + " " + "z" * (1500 - 11)
    (tmp_path / "say.py").write_text(f"print({printed!r}); raise SystemExit(1)\n", encoding="utf-8")
    command = reviewer.ProjectCommand(name="test", argv=[sys.executable, str(tmp_path / "say.py")])
    monkeypatch.setattr(reviewer, "project_commands", lambda _project: [command])
    monkeypatch.setattr(reviewer, "_needs_install", lambda _project: False)
    monkeypatch.setattr(reviewer.shutil, "which", lambda name: name)
    outcome = await GraphController(
        project, RecordingAgent([{"app.js": GOOD_JS + "// a\n"}]), RunSettings(max_repair_rounds=0, plan=False), runner=fast_runner(), model=AgentScript()
    ).run(contract(project))
    kept = (Path(outcome.run_dir) / "run.json").read_text(encoding="utf-8")
    assert "zzzz" in kept, outcome.reason
    assert left(kept) == []


async def test_no_part_of_a_secret_is_left_where_a_resets_output_is_cut(members: Path, tmp_path: Path) -> None:
    (members / "bad.py").write_text(f"print({at(197, PASSWORD, 9)!r} + ' ' + 'z' * 50); raise SystemExit(3)\n", encoding="utf-8")
    session = VerificationSession(members, RunDir.create(members))
    session.reset = f'"{sys.executable}" bad.py'
    reset = session.reset_before_each(RunningApp(url="http://127.0.0.1:1", kind="url"))
    assert reset is not None
    problem = await reset()
    assert problem is not None and "lorem" in problem and left(problem, PASSWORD) == []


# -- the page, as a draft and the Tester read it ------------------------------------------------------


PAGE = """<!doctype html><meta charset="utf-8"><link rel="icon" href="data:,"><title>t</title>
<label>Password <input type=password></label>
<div data-testid=card>%s</div><button>%s</button>%s<div role=alert>%s</div>
<script>if (location.search) fetch("/api/" + "x".repeat(100) + "/%s")</script>"""


@pytest.fixture
def url() -> Iterator[str]:
    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            api = self.path.startswith("/api/")
            body = b"" if api else (PAGE % (at(40), at(60), f"<p>{TOKEN} lorem</p>" * 300, at(200), TOKEN)).encode()
            self.send_response(429 if api else 200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: Any) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


async def test_no_part_of_a_secret_is_left_in_the_page_a_draft_is_made_from(url: str, tmp_path: Path) -> None:
    session = VerificationSession(tmp_path, RunDir.create(tmp_path))
    load = await session.observe(RunningApp(url=url, kind="url"))
    assert load.success and "(truncated)" in load.ui_snapshot
    assert any("button" in said and "lorem" in said for said in load.interactive_elements)
    assert left(load.ui_snapshot) == [] and left("\n".join(load.interactive_elements)) == []


async def test_no_part_of_a_password_the_tester_typed_is_left_in_a_tools_answer(url: str) -> None:
    async with BrowserSession(url) as browser:
        tools = {item.name: item for item in browser.tools()}
        await tools["fill"].ainvoke({"target": {"label": "Password"}, "value": TOKEN})
        assert browser.secrets == [TOKEN]
        for name, given in (
            ("snapshot", {}),
            ("expect", {"kind": "text", "target": {"test_id": "card"}, "equals": "no"}),
            ("expect", {"kind": "attribute", "target": {"role": "alert"}, "attribute": "role", "equals": "no"}),
            ("click", {"target": {"text": "nothing like it"}}),
        ):
            said = str(await tools[name].ainvoke(given))
            assert "lorem" in said and left(said) == [], (name, left(said))
        assert left(json.dumps([[o.actual, o.messages] for o in browser.recorder.observations])) == []


async def test_a_password_the_tester_typed_is_masked_in_what_an_expectation_saw_before_that_is_cut(url: str) -> None:
    typed = "a-password-of-the-testers-own-0123456789"  # in no environment variable: only the session knows it
    async with BrowserSession(url) as browser:
        tools = {item.name: item for item in browser.tools()}
        await tools["fill"].ainvoke({"target": {"label": "Password"}, "value": typed})
        page = browser._page
        assert page is not None
        await page.evaluate("(said) => { document.querySelector('[data-testid=card]').textContent = said }", "x" * 305 + typed)
        said = str(await tools["expect"].ainvoke({"kind": "text", "target": {"test_id": "card"}, "equals": "no"}))
    assert "xxx" in said and left(said, typed) == []


async def test_no_part_of_a_secret_is_left_where_a_rate_limited_request_is_cut(url: str) -> None:
    check = Check.model_validate({"steps": [], "expect": [{"kind": "title", "equals": "no"}]})
    runner = CheckRunner(action_timeout=1.0, expect_timeout=0.3, replay_failed=False, rate_limit_wait=0)
    [result] = await runner.run(f"{url}/?a", [("c", check)])
    assert result.rate_limited and result.rate_limited[0].startswith("GET /api/xxx")
    assert left(result.model_dump_json()) == []


def test_a_rate_limited_request_with_no_mask_is_cut_as_before() -> None:
    seen = RateLimits()
    seen.saw("GET", "http://localhost/" + "a" * 200, 429, None, "http://localhost/")
    assert seen.requests == ["GET /" + "a" * 115]


# -- outside a run, where nobody set a mask, and one mask inside another -------------------------------


LONG = "correct-horse-battery-staple-made-up-0123456789"


def _prompts(model: AgentScript) -> str:
    return "\n".join(str(message.content) for conversations in model.seen.values() for said in conversations for message in said)


async def test_a_diagnosis_masks_the_diff_before_it_cuts_it(tmp_path: Path) -> None:
    failed = CheckResult(criterion_id="c", passed=False, failed_step="step 1")
    failure = Failure(title="It works", check=Check.model_validate({"steps": [], "expect": [{"kind": "no_errors"}]}), result=failed)
    diff = "diff --git a/a.js b/a.js\n--- a/a.js\n+++ b/a.js\n+" + f"{LONG} " * 2000
    model = AgentScript()
    await diagnose([failure], model, tmp_path, diff=diff, server_log=f"{LONG} " * 500, secrets=[LONG])
    said = _prompts(model)
    assert "a.js" in said and checks.MASK in said and left(said, LONG) == []


def test_contexer_test_masks_the_page_before_it_cuts_it(members: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for file in members.iterdir():
        if file.suffix in (".js", ".toml", ".html"):
            file.write_text(file.read_text(encoding="utf-8").replace(PASSWORD, LONG), encoding="utf-8")
    page = members / "index.html"
    page.write_text(page.read_text(encoding="utf-8").replace("</body>", f"<p>{f'{LONG} ' * 200}</p></body>"), encoding="utf-8")
    model = AgentScript(tester=[submit(summary="Tested.")])
    monkeypatch.setattr("contexer.cli.test_cli.build_model", lambda *_a, **_k: model)
    done = CliRunner().invoke(cli, ["test", "Members see a dashboard", "--dir", str(members), "--yes"])
    said = _prompts(model)
    assert {"intent", "tester"} <= set(model.seen), done.output
    assert "Dashboard" in said and checks.MASK in said and left(said, LONG) == []


async def test_a_mask_inside_another_adds_to_it(url: str, tmp_path: Path) -> None:
    """The browser tools know the passwords their agent typed; the agent's run knows the others."""
    async with BrowserSession(url) as browser:
        page = browser._page
        assert page is not None
        await page.evaluate("(said) => { document.body.innerHTML = `<p>${said}</p>` }", "lorem " * 4 + f"{LONG} " * 200)

        @tool
        async def look() -> str:
            """The page."""
            return await browser.snapshot()

        class Done(BaseModel):
            ok: bool

        model = ScriptedChatModel(calls(("look", {})), submit(ok=True))
        ran = await run_agent(AgentSpec(name="a", system_prompt="s", output_schema=Done), model, [look], "Go.", run_dir=None, secrets=[LONG])
    said = "\n".join(str(message.content) for message in ran.messages)
    assert "(truncated)" in said and left(said, LONG) == []


def _checkout(project: Path) -> None:
    for args in (("init", "-q", "-b", "main"), ("config", "user.name", "Dev"), ("config", "user.email", "d@example.com"), ("add", "-A"), ("commit", "-qm", "x")):
        subprocess.run(["git", *args], cwd=project, check=True, capture_output=True)


async def test_what_a_commit_hook_printed_is_masked_before_the_end_of_it_is_kept(members: Path) -> None:
    _checkout(members)
    hook = members / ".git" / "hooks" / "pre-commit"
    # The 600 characters that are kept begin inside the password.
    hook.write_text(f"#!/bin/sh\nprintf 'start {PASSWORD}{'z' * 591}' >&2\nexit 1\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    plan = handoff.plan_handoff(members)
    approved = ContractStore(members).list()[0]
    outcome = RunOutcome(run_id="r", agent="scripted", contract_id=approved.id, terminal="succeeded", reason="", changed_files=["app.js"])
    (members / "app.js").write_text("// changed\n", encoding="utf-8")
    with pytest.raises(handoff.HandoffError) as failed:
        handoff.hand_off(plan, outcome, approved)
    assert "zzz" in str(failed.value) and left(str(failed.value), PASSWORD) == []


def test_what_git_said_of_a_patch_is_masked_before_the_end_of_it_is_kept(members: Path) -> None:
    _checkout(members)
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/acme/members.git"], cwd=members, check=True)
    plan = dataclasses.replace(handoff.plan_handoff(members), remote="origin", repo="acme/members")
    name = f"d/{PASSWORD}{'z' * (400 - 9 - len(': does not exist in index'))}"
    patch = f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n-a\n+b\n".encode()
    outcome = RunOutcome(run_id="r", agent="scripted", contract_id="c", terminal="succeeded", reason="")
    with pytest.raises(handoff.HandoffError) as failed:
        handoff.publish_patch(plan, patch, outcome, ContractStore(members).list()[0], approved_by="dev")
    assert "zzz" in str(failed.value) and left(str(failed.value), PASSWORD) == []


def test_an_issues_comments_are_masked_before_they_are_cut(members: Path) -> None:
    client: Any = SimpleNamespace(
        comments=lambda _number: [{"user": {"login": "dev"}, "body": f"{LONG} " * 60, "created_at": "2026-12-01T00:00:00Z"} for _ in range(6)],
        permission=lambda _login: "write",
    )
    config = members / "contexer.toml"
    config.write_text(config.read_text(encoding="utf-8").replace(PASSWORD, LONG), encoding="utf-8")
    [source] = issue_cli._discussion(Console(), client, 7, "GitHub issue #7", members)
    assert checks.MASK in source.text and left(source.text, LONG) == []


def test_with_no_mask_set_the_keys_of_the_environment_are_masked_all_the_same() -> None:
    assert "lorem" in checks.show_item(at(80)) and left(checks.show_item(at(80))) == []


async def test_a_replay_leaves_nothing_of_its_mask_behind(url: str) -> None:
    check = Check.model_validate({"steps": [], "expect": [{"kind": "title", "equals": "t"}]})
    await CheckRunner(secrets=[PASSWORD]).run(url, [("c", check)])
    assert checks.show_item(PASSWORD) == f'"{PASSWORD}"'  # another project's page may say this word


async def test_a_value_that_begins_another_one_leaves_nothing_of_it(url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTEXER_TEST_NAME", PASSWORD)
    steps = [{"action": "fill", "target": {"label": "Password"}, "value": "${CONTEXER_TEST_NAME}"}]
    check = Check.model_validate({"steps": steps, "expect": [{"kind": "text", "target": {"test_id": "card"}, "equals": LONG}]})
    [result] = await CheckRunner(secrets=[LONG], expect_timeout=0.3, replay_failed=False).run(url, [("c", check)])
    said = result.model_dump_json()
    assert not result.passed and checks.MASK in said and "battery" not in said


async def test_no_part_of_a_token_is_left_in_what_a_page_told_the_tester_or_a_sign_in(url: str) -> None:
    async with BrowserSession(url) as browser:
        page = browser._page
        assert page is not None
        said = await browser._visible_messages(page)
        assert "lorem" in str(said) and left(str(said)) == []
    flow = Check.model_validate({"steps": [], "expect": [{"kind": "title", "equals": "no"}]})
    with pytest.raises(SignInError) as failed:
        await CheckRunner(expect_timeout=0.3).sign_in(url, "/", flow)
    assert "lorem" in str(failed.value) and left(str(failed.value)) == []


async def test_no_part_of_a_token_is_left_in_why_a_model_could_not_answer() -> None:
    class Refuses(ScriptedChatModel):
        async def _agenerate(self, *_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError(at(500))

    class Done(BaseModel):
        ok: bool

    ran = await run_agent(AgentSpec(name="a", system_prompt="s", output_schema=Done), Refuses(), [], "Go.", run_dir=None)
    assert ran.status == "model_error" and "lorem" in ran.error and left(ran.error) == []


@pytest.mark.parametrize("inside", [4, 12, 24])
async def test_no_part_of_a_token_is_left_around_the_place_where_a_calls_json_breaks(tmp_path: Path, inside: int) -> None:
    """Fifty characters before the place and twenty-five after it are shown: a token at either edge is masked first."""
    class Done(BaseModel):
        ok: bool

    before = f'{{"calls": [{{"tool": "submit", "arguments": {{"ok": "{TOKEN} {"y" * (50 - inside - 2)}"'
    broken = f"{before}: null, {'z' * (25 - inside - 8)} {TOKEN}\"}}}}]}}"
    seen: list[str] = []

    def answers(prompt: str, _model: str | None, _timeout: float) -> agent_cli.CLIReply:
        seen.append(prompt)
        return agent_cli.CLIReply(text=broken if len(seen) == 1 else '{"calls": [{"tool": "submit", "arguments": {"ok": true}}]}')

    model = agent_cli.ClaudeCodeChatModel(runner=answers)
    ran = await run_agent(AgentSpec(name="a", system_prompt="s", output_schema=Done), model, [], "Go.", run_dir=tmp_path)
    told = seen[1].split("## Result of submit")[1].split("# Tools")[0]
    assert ran.status == "ok" and "delimiter" in told and "yyyy" in told and left(told) == [], told
    assert left((tmp_path / "agents" / "a.jsonl").read_text(encoding="utf-8")) == []


# -- a model's command line ---------------------------------------------------------------------------


def test_no_part_of_a_key_is_left_where_the_claude_command_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    key = "sk-" + "a1B2c3D4" * 5
    monkeypatch.setattr(agent_cli, "_communicate", lambda *_args: (1, "start " + key + " " + "z" * (400 - 11)))
    monkeypatch.setattr(agent_cli.shutil, "which", lambda name: name)
    with pytest.raises(agent_cli.LLMError) as failed:
        agent_cli.run_claude("hello", None, 5.0)
    assert "zzz" in str(failed.value) and left(str(failed.value), key) == []
    assert left(str(agent_cli._failure(at(400, key, 20))), key[3:]) == []


@pytest.mark.parametrize("kind", ["ghp_", "gho_", "ghs_", "ghu_", "ghr_", "github_pat_"])
@pytest.mark.parametrize("around", ["token %s here", "/api/x?t=%s", '{"k": "%s"}', "\\n%s", "x" * 70 + "%s"])
def test_a_token_shaped_like_githubs_is_masked_though_nobody_named_it(kind: str, around: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """One in a file or on a page is not the one Contexer runs with, so no list of known values holds it."""
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    token = kind + "a1B2" * 9
    sep = " " if around.startswith("xx") else ""
    said = masked_first(around.replace("%s", sep + token))
    assert "a1B2" not in said and kind in said, said


@pytest.mark.parametrize("name", ["ghp_short", "my_ghp_" + "a" * 40, "github_pattern_for_the_names_of_all_our_branches", "ghs_status_of_the_build_in_the_list_view"])
def test_a_name_that_only_begins_like_a_token_stays(name: str) -> None:
    assert masked_first(f"see {name}.") == f"see {name}."
