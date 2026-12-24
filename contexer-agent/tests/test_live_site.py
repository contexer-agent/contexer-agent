"""Steps nobody has approved are not run on a live site without `--allow-remote` (#330)."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.appserver import AppStartError
from contexer.cli import app, gate_cli, run_cli
from contexer.cli.live_site import is_local_target, refusal
from contexer.contract import ContractStore

LIVE = "https://me:hunter2-word@shop.example.com/app"
GOAL = "Users can add a task"
CONTRACT = {
    "id": "heading",
    "goal": "The heading is there",
    "criteria": [{"id": "h", "description": "heading", "check": {"steps": [], "expect": [{"kind": "visible", "target": {"text": "hi"}}]}}],
}


class Reached:
    """What a command got to: the addresses it opened, and the models it called."""

    def __init__(self) -> None:
        self.opened: list[str | None] = []
        self.models = 0


class Model:
    model = "scripted"

    def __init__(self, reached: Reached) -> None:
        self.reached = reached

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        self.reached.models += 1
        raise RuntimeError("no model answers in this test")


@pytest.fixture
def reached(monkeypatch: pytest.MonkeyPatch) -> Reached:
    seen = Reached()

    @contextmanager
    def opened(_project: Any, url: str | None = None, **_kwargs: Any) -> Iterator[Any]:
        seen.opened.append(url)
        raise AppStartError("the app was asked for")
        yield

    for module in (gate_cli, run_cli):
        monkeypatch.setattr(module, "open_app", opened)
        monkeypatch.setattr(module, "compiler_llm", lambda *_a, **_k: Model(seen))
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "check_free_quota", lambda *_a, **_k: None)
    return seen


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    root.mkdir()
    (root / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")
    return root


def _call(project: Path, *args: str) -> tuple[int, str]:
    if args[0] == "run":
        turns = project.parent / "turns.json"
        turns.write_text(json.dumps([{"app.js": ""}]), encoding="utf-8")
        args = (*args, "--agent", "scripted", "--model", str(turns))
    result = CliRunner().invoke(app, [*args, "--dir", str(project)], env={"COLUMNS": "300"})
    return result.exit_code, " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())


def _approved(project: Path, status: str = "approved") -> None:
    folder = project / ".contexer" / "contracts"
    folder.mkdir(parents=True)
    (folder / "heading.json").write_text(json.dumps(CONTRACT), encoding="utf-8")
    if status == "draft":
        return
    ContractStore(project).approve("heading", "tester")
    if status == "modified":
        file = folder / "heading.json"
        file.write_text(file.read_text(encoding="utf-8").replace('"hi"', '"hello"'), encoding="utf-8")


BEFORE_APPROVAL = pytest.mark.parametrize("command", [("verify", GOAL), ("contract", "draft", GOAL), ("run", GOAL)], ids=lambda c: c[0])


@BEFORE_APPROVAL
def test_a_public_address_is_refused_before_a_model_or_a_page(project: Path, reached: Reached, command: tuple[str, ...]) -> None:
    code, out = _call(project, *command, "--url", LIVE)
    assert code == 2, out
    assert "shop.example.com" in out and "--allow-remote" in out and "for real" in out
    assert "hunter2" not in out  # an address can carry a password
    assert reached.opened == [] and reached.models == 0
    assert not (project / ".contexer" / "runs").exists()


@BEFORE_APPROVAL
def test_with_the_flag_it_goes_on(project: Path, reached: Reached, command: tuple[str, ...]) -> None:
    _call(project, *command, "--url", LIVE, "--allow-remote")
    assert reached.opened == [LIVE]


@BEFORE_APPROVAL
@pytest.mark.parametrize("url", ["http://localhost:3000", "http://192.168.1.20:8080"])
def test_this_machine_and_a_private_network_are_not_asked_about(project: Path, reached: Reached, command: tuple[str, ...], url: str) -> None:
    _, out = _call(project, *command, "--url", url)
    assert reached.opened == [url] and "for real" not in out


@pytest.mark.parametrize("command", [("verify", "--contract", "heading"), ("verify", "--all"), ("replay",)], ids=" ".join)
def test_a_replay_on_a_public_address_goes_on_and_says_once_that_it_is_real(
    project: Path, reached: Reached, command: tuple[str, ...]
) -> None:
    _approved(project)
    _, out = _call(project, *command, "--url", LIVE)
    assert reached.opened == [LIVE]
    assert out.count("for real") == 1 and "shop.example.com" in out and "hunter2" not in out
    _, local = _call(project, *command, "--url", "http://127.0.0.1:9")
    assert "for real" not in local


def test_the_note_stays_out_of_the_json_on_stdout(project: Path, reached: Reached) -> None:
    result = CliRunner().invoke(app, ["replay", "--dir", str(project), "--url", LIVE, "--json"])
    assert "for real" in result.stderr
    json.loads(result.stdout)


@pytest.mark.parametrize("args", [(GOAL,), ("--contract", "heading")], ids=["crew", "contract"])
def test_a_run_whose_checks_are_approved_first_is_told_and_not_refused(
    project: Path, reached: Reached, monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...]
) -> None:
    """With a crew model the checks are shown for approval before one is replayed; a contract was approved already."""
    _approved(project)

    class Started(Exception):
        pass

    def started(*_a: Any, **_k: Any) -> Any:
        raise Started

    monkeypatch.setattr(run_cli, "execute_graph", started)
    if args == (GOAL,):
        monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: Model(reached))
        monkeypatch.setattr(run_cli, "unenforceable", lambda *_a, **_k: "")
    turns = project.parent / "turns.json"
    turns.write_text(json.dumps([{"app.js": ""}]), encoding="utf-8")
    result = CliRunner().invoke(app, ["run", *args, "--dir", str(project), "--url", LIVE, "--agent", "scripted", "--model", str(turns)])
    assert isinstance(result.exception, Started), result.output
    assert " ".join(result.output.split()).count("for real") == 1


REPLAYS = pytest.mark.parametrize("command", [("verify", "--contract", "heading"), ("verify", "--all"), ("replay",)], ids=" ".join)


@REPLAYS
@pytest.mark.parametrize("status", ["draft", "modified"])
def test_a_contract_not_approved_as_it_is_now_is_refused_by_name(project: Path, reached: Reached, command: tuple[str, ...], status: str) -> None:
    _approved(project, status)
    code, out = _call(project, *command, "--url", LIVE)
    assert code == 2 and reached.opened == [], out
    assert "heading" in out and status in out and "shop.example.com" in out and "--allow-remote" in out
    assert "contract approve heading" in out and "commit" in out and "hunter2" not in out
    assert out.index("contract approve") < out.index("--allow-remote")  # the gate in CI has no such flag to add


@REPLAYS
@pytest.mark.parametrize("status", ["draft", "modified"])
def test_an_unapproved_contract_goes_on_with_the_flag_and_on_this_machine(
    project: Path, reached: Reached, command: tuple[str, ...], status: str
) -> None:
    _approved(project, status)
    _, out = _call(project, *command, "--url", LIVE, "--allow-remote")
    _call(project, *command, "--url", "http://127.0.0.1:9")
    assert reached.opened == [LIVE, "http://127.0.0.1:9"] and out.count("for real") == 1


def test_the_gate_reads_a_refusal_as_needs_action(project: Path, reached: Reached) -> None:
    """action.yml reads the outcome from the JSON, and posts it: a refusal with no JSON would be an error with no status."""
    _approved(project, "modified")
    result = CliRunner().invoke(app, ["replay", "--dir", str(project), "--url", LIVE, "--json"])
    decision = json.loads(result.stdout)["decision"]
    assert result.exit_code == 2 and decision["outcome"] == "needs_action" and "heading" in " ".join(decision["reasons"])
    assert reached.opened == [] and "hunter2" not in result.output


def _run(project: Path, reached: Reached, monkeypatch: pytest.MonkeyPatch, *args: str) -> tuple[bool, str]:
    """`contexer run` with a crew model: whether the run began, and what was printed."""
    began: list[bool] = []

    def started(*_a: Any, **_k: Any) -> Any:
        began.append(True)
        raise RuntimeError("begun")

    monkeypatch.setattr(run_cli, "execute_graph", started)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: Model(reached))
    monkeypatch.setattr(run_cli, "unenforceable", lambda *_a, **_k: "")
    _, out = _call(project, "run", *args, "--url", LIVE)
    return bool(began), out


@pytest.mark.parametrize("args", [(GOAL,), ("--contract", "heading"), ("--resume", "some-run")], ids=["goal", "draft", "resume"])
def test_a_run_that_approves_unread_checks_needs_the_flag(
    project: Path, reached: Reached, monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...]
) -> None:
    _approved(project, "draft")
    began, out = _run(project, reached, monkeypatch, *args, "--yes")
    assert not began and reached.models == 0 and "--allow-remote" in out and "--yes" in out and "hunter2" not in out
    assert ContractStore(project).load("heading").status == "draft"  # refused before the approval is written
    began, out = _run(project, reached, monkeypatch, *args, "--yes", "--allow-remote")
    assert began, out


@pytest.mark.parametrize("args", [(GOAL,), ("--resume", "some-run"), ("--contract", "heading", "--yes")], ids=["goal", "resume", "approved"])
def test_checks_a_person_approves_need_no_flag(
    project: Path, reached: Reached, monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...]
) -> None:
    _approved(project)
    began, out = _run(project, reached, monkeypatch, *args)
    assert began and out.count("for real") == 1, out


# -- which addresses are local -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    ["http://localhost.:3000", "http://app.localhost.", "http://127.1:8080", "http://0x7f.1", "http://2130706433", "http://web:3000",
     "http://my_app-1:80", "http://nas.lan", "http://100.64.0.1", "http://100.127.255.254:8080", " \u00a0http://localhost:3000\u00a0 ",
     "http://[::ffff:127.0.0.1]:3000", "HTTP://LOCALHOST"],
)  # fmt: skip
def test_more_names_for_this_machine_and_a_private_network(url: str) -> None:
    assert is_local_target(url)


@pytest.mark.parametrize(
    "url",
    ["http://100.63.255.255", "http://100.128.0.1", "http://134744072", "http://0x08080808", "http://8.8.2056", "http://010.0.0.1",
     "http://evil\u3002com", "http://evil%2ecom", "http://\uff10x08080808", "http://plan.evil.com", "http://ai.", "http://[::ffff:8.8.8.8]",
     "http://web@evil.com", "http://999.1.1.1", "http://1.2.3.4.5", "http://[bad"],
)  # fmt: skip
def test_what_only_looks_local_is_not(url: str) -> None:
    """A browser reads a number as an IPv4 address, `%2e` and an ideographic full stop as a dot."""
    assert not is_local_target(url)


def test_the_live_site_is_named_and_not_a_part_of_a_password() -> None:
    """A `/` typed as it is in a password ends the host for a parser: what it reads as the host is the user name."""
    refused = refusal("https://deploy.bot:hunter/2@shop.example.com", False)
    assert refused is not None and "shop.example.com is not on this machine" in refused[0] and "deploy" not in refused[0]
    assert not is_local_target("https://localhost:hunter/2@shop.example.com")


BACKSLASH = ["http://evil.example\\@localhost/", "http://localhost\\.evil.example/", "\u00a0http://evil.example\\@localhost/"]


@pytest.mark.parametrize("url", BACKSLASH, ids=["user", "host", "space"])
@pytest.mark.parametrize("command", [("verify", GOAL), ("run", GOAL), ("replay",), ("replay", "--allow-remote"), ("test", GOAL, "--allow-remote")], ids=" ".join)
def test_an_address_with_a_backslash_is_refused(project: Path, reached: Reached, command: tuple[str, ...], url: str) -> None:
    """A browser reads the backslash as a slash, so the host it opens is not the one Python reads."""
    _approved(project)
    code, out = _call(project, *command, "--url", url)
    assert code == 2 and "backslash" in out and reached.opened == [] and reached.models == 0, out
    assert not is_local_target(url)


@pytest.mark.parametrize("space", [" ", "\u00a0", "\t"])
def test_a_space_before_the_address_does_not_hide_a_live_site(project: Path, reached: Reached, space: str) -> None:
    code, out = _call(project, "verify", GOAL, "--url", space + LIVE)
    assert code == 2 and "shop.example.com" in out and reached.opened == []
