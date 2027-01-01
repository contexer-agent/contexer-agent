"""A run never loses the person's only copy of a file that holds secrets.

No snapshot holds such a file (``test_snapshot_secrets.py``), so a restore cannot bring one back that the coding
agent deleted or wrote over. ``checkpoint/kept.py`` keeps the bytes outside the project from before the first
coding turn. A run puts back what is missing and writes over nothing: what changed may be what the person typed.
Whole runs with a scripted agent; the page and the checks' runner are stand-ins, so no browser.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import stat
import subprocess
import sys
import threading
import types
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.agents import ScriptedAgent
from contexer.appserver import open_app
from contexer.checkpoint import kept as kept_module
from contexer.checkpoint.kept import KeptSecrets
from contexer.checkpoint.lock import run_lock
from contexer.checkpoint.outside import changed, fingerprint
from contexer.checkpoint.shadow import ShadowRepo
from contexer.cli import app as cli
from contexer.config.user import contexer_home
from contexer.contract import ContractStore
from contexer.controller import RunSettings
from contexer.controller.models import RunOutcome
from contexer.crew.diagnoser import known_of_the_change
from contexer.graph import GraphController
from contexer.graph.context import RunEvent
from contexer.graph.engine import ResumeError
from contexer.graph.kept_secrets import _line, drop_when_as_before
from contexer.observer.models import BrowserObservation
from contexer.observer.playwright import PlaywrightObserver
from contexer.secretfiles import is_secret_file
from contexer.verification.checks import CheckResult
from contexer.verification.runner import CheckRunner
from tests.loop_helpers import CONTRACT_ID, copy_todo

ENV, KEY = ".env.production", "certs/k.pem"
MINE = "FLAG=off\nONLY=copy-7f3a\n"
Turn = dict[str, str | None]


class _Checks(CheckRunner):
    """Answers every check with what ``holds`` says of the project, and opens no page."""

    def __init__(self, project: Path, holds: Callable[[Path], bool]) -> None:
        super().__init__()
        self.project, self.holds = project, holds

    async def run(self, url: str, checks: Any, *_args: Any, **_kwargs: Any) -> list[CheckResult]:
        passed = self.holds(self.project)
        return [CheckResult(criterion_id=cid, passed=passed, failed_step=None if passed else "expected more") for cid, _check in checks]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    async def observe(_self: Any, url: str, **_kwargs: Any) -> BrowserObservation:
        return BrowserObservation(url=url, success=True, ui_snapshot='- heading "Todo"', html="<h1>Todo</h1>", page_title="Todo")

    monkeypatch.setattr(PlaywrightObserver, "observe", observe)
    root = copy_todo(tmp_path)
    _write(root, ENV, MINE)
    _write(root, KEY, "my key\n")
    return root


def _write(root: Path, path: str, text: str) -> None:
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_bytes(text.encode("utf-8"))


def _read(root: Path, path: str) -> str | None:
    return (root / path).read_text(encoding="utf-8") if (root / path).is_file() else None


def _never(_project: Path) -> bool:
    return False


async def _run(project: Path, turns: list[Turn], holds: Callable[[Path], bool] = _never, rounds: int = 0) -> tuple[RunOutcome, list[str]]:
    said: list[str] = []
    controller = GraphController(
        project, ScriptedAgent(turns), RunSettings(max_repair_rounds=rounds, review=False), runner=_Checks(project, holds),
        on_event=lambda kind, text: said.append(text),
    )  # fmt: skip
    return await controller.run(ContractStore(project).load(CONTRACT_ID)), said


def _copies() -> list[Path]:
    """Every file under the per-user folder that holds the person's text."""
    return [f for f in contexer_home().rglob("*") if f.is_file() and b"copy-7f3a" in f.read_bytes()]


def _cli(*args: str, answer: str | None = None, code: int = 0) -> str:
    done = CliRunner().invoke(cli, list(args), input=answer)
    assert done.exit_code == code, done.output
    return " ".join(done.output.split())


def _no_page(monkeypatch: pytest.MonkeyPatch) -> None:
    async def observe(_self: Any, url: str, **_kwargs: Any) -> BrowserObservation:
        return BrowserObservation(url=url, success=False, error="no answer")

    monkeypatch.setattr(PlaywrightObserver, "observe", observe)


def _kept(project: Path, run: str = "r1") -> KeptSecrets:
    """A run's copy, as another process reads it from the disk."""
    kept = KeptSecrets(project, run)
    assert kept.keep() == []
    return KeptSecrets(project, run)


def _held(kept: KeptSecrets, number: int, path: str) -> str:
    return (kept.folder / f"{(kept.files(number) or {})[path]['copy']}.key").read_text(encoding="utf-8")


def _link(target: str | Path, link: Path, folder: bool = False) -> None:
    try:
        os.symlink(target, link, target_is_directory=folder)
    except OSError:
        pytest.skip("this account cannot make links")


# -- the end of a run -------------------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("passes", [False, True])
async def test_a_file_the_agent_deleted_is_put_back_whatever_the_run_ends_as(project: Path, passes: bool) -> None:
    outcome, _said = await _run(project, [{ENV: None, KEY: None, "app.js": "//1\n"}], lambda _p: passes)
    assert outcome.terminal == ("succeeded" if passes else "needs_human")
    assert (_read(project, ENV), _read(project, KEY)) == (MINE, "my key\n")
    assert f"Put back as it was before the run, because it was gone: {ENV}, {KEY}." in " ".join([outcome.reason, *outcome.caveats])
    # Named as a change too: what ran beside the turn, such as a dev server, may have gone on without the file.
    assert outcome.outside_changes == [ENV, KEY] and "The checks may rest on files" in " ".join([outcome.reason, *outcome.caveats])
    assert "copy-7f3a" not in outcome.model_dump_json()
    assert _copies() == []  # the project holds it again, so no second copy is left behind


@pytest.mark.anyio
async def test_the_checks_run_on_the_file_that_was_put_back(project: Path) -> None:
    """Put back after the last check, a file was in the result that no check had seen: they had passed without it."""
    outcome, said = await _run(project, [{ENV: None, KEY: "x\n", "app.js": "//1\n"}], lambda p: _read(p, ENV) is None)
    assert outcome.terminal != "succeeded" and _read(project, ENV) == MINE
    first = next(line for line in said if "Put back" in line)
    assert ENV in first and "contexer restore" not in first  # the run holds the lock: that command would be refused now


SERVER = """
import http.server, os, sys, threading, time
def load():
    env = "locked" if os.path.exists(".env.production") else "open"
    open("../served", "w").write(env)
    return env
state = {"env": load(), "seen": os.stat("app.js").st_mtime_ns}
def watch():  # as a dev server that starts the app again when its code changes, and does not watch .env files
    while True:
        time.sleep(0.05)
        seen = os.stat("app.js").st_mtime_ns if os.path.exists("app.js") else state["seen"]
        if seen != state["seen"]:
            state.update(env=load(), seen=seen)
class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(state["env"].encode())
    def log_message(self, *args):
        pass
threading.Thread(target=watch, daemon=True).start()
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Page).serve_forever()
"""


@pytest.mark.anyio
@pytest.mark.parametrize("started_by", ["contexer", "the person"])
async def test_the_checks_after_a_file_is_put_back_and_what_is_said_of_them(project: Path, started_by: str) -> None:
    """The file is on the disk again before the checks, and the server that reloaded during the turn runs without it.

    One that Contexer started is started again with the file (#341). One at ``--url`` goes on, and the checks pass on it.
    """
    from contexer.github.handoff import pull_request_body

    class Agent(ScriptedAgent):
        async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
            turn = await super().run_turn(workdir, prompt, **kwargs)
            for _ in range(200 if len(self.prompts) == 2 else 0):  # a turn takes minutes: the reload is over before it ends
                if _read(project.parent, "served") == "open":
                    break
                await asyncio.sleep(0.05)
            return turn

    class Asks(_Checks):
        async def run(self, url: str, checks: Any, *args: Any, **kwargs: Any) -> list[CheckResult]:
            with urllib.request.urlopen(url, timeout=10) as page:
                shown = page.read().decode()
            seen.append(shown)
            self.holds = lambda _project: len(agent.prompts) > 1  # the first attempt asks for the repair that deletes the file
            return await super().run(url, checks, *args, **kwargs)

    _write(project, "server.py", SERVER)
    _write(project, "contexer.toml", f"[app]\nstart = '\"{Path(sys.executable).as_posix()}\" server.py {{port}}'\nready_timeout = 60\n")
    seen: list[str] = []
    agent = Agent([{"app.js": "//1\n"}, {ENV: None, "app.js": "//2\n"}])
    contract = ContractStore(project).load(CONTRACT_ID)
    with open_app(project) if started_by == "the person" else contextlib.nullcontext() as own:
        controller = GraphController(
            project, agent, RunSettings(max_repair_rounds=1, review=False), runner=Asks(project, _never), url=own.url if own else None
        )
        outcome = await controller.run(contract)
    assert (seen[0], seen[-1]) == ("locked", "locked" if started_by == "contexer" else "open")
    assert outcome.terminal == "succeeded" and _read(project, ENV) == MINE, outcome.reason
    assert outcome.outside_changes == [ENV] and any("The checks may rest on files" in caveat for caveat in outcome.caveats)
    assert "Opened as a draft" in pull_request_body(outcome, contract)


@pytest.mark.anyio
async def test_a_file_the_agent_wrote_over_is_left_with_the_command_that_restores_it(project: Path) -> None:
    outcome, _said = await _run(project, [{ENV: "FLAG=x\n", "app.js": "//1\n"}, {"app.js": "//2\n"}], rounds=1)
    assert _read(project, ENV) == "FLAG=x\n"
    assert (
        f"Changed since the run began, by the agent or by you, and left as it is: {ENV}. To go back to the version from before the run: "
        f"`contexer restore {outcome.run_id} --secrets` (it saves a copy of the present one first)."
    ) in outcome.reason
    said = _cli("restore", outcome.run_id, "--secrets", "--dir", str(project))
    assert _read(project, ENV) == MINE and ENV in said and "copy-7f3a" not in said
    assert _read(project, "app.js") == "//1\n"  # only the secret files
    # What it wrote over was kept first: the person may have edited the file since.
    assert f"contexer restore {outcome.run_id} --secrets --kept 1" in said
    _cli("restore", outcome.run_id, "--secrets", "--kept", "1", "--dir", str(project))
    assert _read(project, ENV) == "FLAG=x\n"


class _Person(ScriptedAgent):
    """While the agent works, the person types a new key into their own file."""

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        turn = await super().run_turn(workdir, prompt, **kwargs)
        _write(workdir, ENV, "TYPED=by the person\n")
        return turn


@pytest.mark.anyio
@pytest.mark.parametrize(("wrote", "put_back"), [("theirs\n", False), (None, True)])
async def test_the_event_says_whether_a_file_was_put_back(project: Path, monkeypatch: pytest.MonkeyPatch, wrote: str | None, put_back: bool) -> None:
    """The run view shows files that go back; a file that was only named did not (``cli/gestures.py``)."""
    monkeypatch.setattr("contexer.graph.nodes.put_back_missing", lambda ctx: [])  # it is missing until the end
    events: list[RunEvent] = []
    controller = GraphController(
        project, ScriptedAgent([{ENV: wrote, "app.js": "//1\n"}]), RunSettings(max_repair_rounds=0, review=False),
        runner=_Checks(project, lambda _project: True), on_detail=events.append,
    )  # fmt: skip
    await controller.run(ContractStore(project).load(CONTRACT_ID))
    assert [event.data.get("put_back") for event in events if event.kind == "revert" and ENV in event.message] == [put_back]


@pytest.mark.anyio
async def test_a_run_that_goes_back_to_the_start_writes_over_nothing_a_person_may_have_typed(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """0.11.0 left the file; putting the old one back in its place lost the person's newer key."""
    _no_page(monkeypatch)
    said: list[str] = []
    agent = _Person([{KEY: None, "app.js": "throw 1\n"}])
    controller = GraphController(
        project, agent, RunSettings(max_repair_rounds=0, review=False), runner=_Checks(project, _never), on_event=lambda _k, text: said.append(text)
    )
    outcome = await controller.run(ContractStore(project).load(CONTRACT_ID))
    assert outcome.best_attempt is None, outcome.reason
    assert (_read(project, ENV), _read(project, KEY)) == ("TYPED=by the person\n", "my key\n")
    line = next(line for line in said if "restored the project as it was" in line)
    assert f"except {ENV}, which no snapshot holds" in line
    assert f"left as it is: {ENV}." in outcome.reason and f"`contexer restore {outcome.run_id} --secrets`" in outcome.reason


@pytest.mark.anyio
async def test_a_run_does_not_say_the_project_is_as_it_was_when_a_file_is_not(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _no_page(monkeypatch)
    _outcome, said = await _run(project, [{".env.staging": "MADE=1\n", "app.js": "throw 1\n"}])
    line = next(line for line in said if "No attempt produced a working app" in line)
    assert "as it was." not in line and ".env.staging" in line
    assert _read(project, ".env.staging") == "MADE=1\n"  # never deleted: code cannot tell whose it is


@pytest.mark.anyio
async def test_nothing_is_kept_when_no_such_file_changed(project: Path) -> None:
    during: list[Path] = []

    def holds(_project: Path) -> bool:
        during.extend(_copies())
        return True

    outcome, _said = await _run(project, [{"app.js": "//1\n"}], holds)
    assert outcome.terminal == "succeeded" and "--secrets" not in outcome.reason
    assert during and _copies() == []
    kept = during[0]
    assert contexer_home() / "kept" in kept.parents and project not in kept.parents
    assert outcome.run_id in kept.parts


@pytest.mark.anyio
@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no owner-only mode bits")
async def test_the_copy_is_for_its_owner_only(project: Path) -> None:
    await _run(project, [{ENV: "FLAG=x\n", "app.js": "//1\n"}])
    copies = _copies()
    assert copies
    for file in copies:
        assert stat.S_IMODE(file.stat().st_mode) == 0o600
        assert stat.S_IMODE(file.parent.stat().st_mode) == 0o700


@pytest.mark.anyio
async def test_the_copy_is_in_no_run_folder_and_no_git_store(project: Path) -> None:
    await _run(project, [{ENV: "FLAG=x\n", "app.js": "//1\n"}])
    held = [f for f in (project / ".contexer").rglob("*") if f.is_file() and b"copy-7f3a" in f.read_bytes()]
    assert held == [] and "copy-7f3a" not in ShadowRepo(project)._git("cat-file", "--batch-all-objects", "--batch")


@pytest.mark.anyio
async def test_a_secret_in_a_build_folder_is_kept_and_named_too(project: Path) -> None:
    """`build/` is snapshotted, so a restore puts its other files back; it was not looked in for secret files."""
    _write(project, "build/k.pem", MINE)
    outcome, _said = await _run(project, [{"build/k.pem": None, "app.js": "//1\n"}])
    assert "gone: build/k.pem." in outcome.reason and outcome.outside_changes == ["build/k.pem"] and _read(project, "build/k.pem") == MINE


# -- a run that stops -------------------------------------------------------------------------------------


class _Stopped(ScriptedAgent):
    """Writes its files, and then the run is stopped (Ctrl+C) or killed inside its turn."""

    def __init__(self, turns: list[Turn], ends: type[BaseException]) -> None:
        super().__init__(turns)
        self.ends = ends

    async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
        turn = await super().run_turn(workdir, prompt, **kwargs)
        if len(self.prompts) == 1:
            raise self.ends("stopped")
        return turn


class _Killed(BaseException):
    """The process is gone: no code of the run's end is reached."""


async def _stop(project: Path, agent: ScriptedAgent, holds: Callable[[Path], bool] = _never) -> RunOutcome:
    first = GraphController(project, agent, RunSettings(max_repair_rounds=0, review=False), runner=_Checks(project, holds))
    with pytest.raises(asyncio.CancelledError):
        await first.run(ContractStore(project).load(CONTRACT_ID))
    assert first.last_outcome is not None
    return first.last_outcome


async def _resume(project: Path, agent: ScriptedAgent, run: str, holds: Callable[[Path], bool] = _never) -> RunOutcome:
    return await GraphController(project, agent, RunSettings(max_repair_rounds=0, review=False), runner=_Checks(project, holds)).resume(run)


@pytest.mark.anyio
async def test_a_stop_puts_a_missing_file_back_and_leaves_a_changed_one(project: Path) -> None:
    agent = _Stopped([{ENV: "FLAG=on\n", KEY: None, "app.js": "//1\n"}, {}], asyncio.CancelledError)
    on = lambda p: "FLAG=on" in (_read(p, ENV) or "")  # noqa: E731
    stopped = await _stop(project, agent, on)
    assert (_read(project, ENV), _read(project, KEY)) == ("FLAG=on\n", "my key\n")
    assert f"the project as it was, except {ENV}" in stopped.reason and f"contexer restore {stopped.run_id} --secrets" in stopped.reason

    outcome = await _resume(project, agent, stopped.run_id, on)
    assert outcome.terminal == "succeeded", outcome.reason
    assert _read(project, ENV) == "FLAG=on\n" and outcome.outside_changes == [ENV]  # changed before the stop, and still named


@pytest.mark.anyio
@pytest.mark.parametrize("ends", [asyncio.CancelledError, "kill"])
async def test_what_a_person_types_between_a_stop_and_a_resume_stays(project: Path, monkeypatch: pytest.MonkeyPatch, ends: Any) -> None:
    _no_page(monkeypatch)
    turns: list[Turn] = [{ENV: "FLAG=on\n", ".env.staging": "KEY=placeholder\n", "app.js": "//1\n"}, {"app.js": "throw 2\n"}]
    if ends == "kill":
        agent = _Stopped(turns, _Killed)
        with pytest.raises(_Killed):
            await GraphController(project, agent, RunSettings(review=False), runner=_Checks(project, _never)).run(ContractStore(project).load(CONTRACT_ID))
        run = next((project / ".contexer" / "runs").iterdir()).name
    else:
        agent = _Stopped(turns, ends)
        run = (await _stop(project, agent)).run_id
    _write(project, ENV, "ROTATED=by the person\n")
    _write(project, ".env.staging", "KEY=real\n")
    outcome = await _resume(project, agent, run)
    assert (_read(project, ENV), _read(project, ".env.staging")) == ("ROTATED=by the person\n", "KEY=real\n")
    assert _held(KeptSecrets(project, run), 0, ENV) == MINE  # the one copy is from before the first turn, and stays so
    assert f"contexer restore {run} --secrets" in outcome.reason


@pytest.mark.anyio
async def test_a_stop_late_in_the_end_of_a_run_does_not_lose_what_the_copy_says(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The agent changed the file and changed it back. The copy was dropped first, so a resume said none had been made."""
    from contexer.graph import nodes

    def stop(*_args: Any, **_kwargs: Any) -> None:
        raise asyncio.CancelledError

    agent = ScriptedAgent([{ENV: "FLAG=x\n", "app.js": "//1\n"}, {ENV: MINE, "app.js": "//2\n"}])
    controller = GraphController(project, agent, RunSettings(max_repair_rounds=1, review=False), runner=_Checks(project, _never))
    with monkeypatch.context() as patched:
        patched.setattr(nodes, "write_run_evidence", stop)
        with pytest.raises(asyncio.CancelledError):
            await controller.run(ContractStore(project).load(CONTRACT_ID))
    assert controller.last_outcome is not None
    outcome = await _resume(project, agent, controller.last_outcome.run_id)
    assert "copy" not in outcome.reason and "cannot put it back" not in outcome.reason and _copies() == []


@pytest.mark.anyio
async def test_the_put_back_at_the_end_is_over_before_a_stop_can_begin(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """In a worker thread it went on writing after Ctrl+C, beside the code that ends a stopped run."""
    on: list[str] = []
    real = KeptSecrets._write

    def write(self: KeptSecrets, *args: Any, **kwargs: Any) -> None:
        on.append(threading.current_thread().name)
        real(self, *args, **kwargs)

    keep = KeptSecrets.keep
    monkeypatch.setattr(KeptSecrets, "_write", write)
    monkeypatch.setattr(KeptSecrets, "keep", lambda self: (on.append(threading.current_thread().name), keep(self))[1])
    await _run(project, [{ENV: None, "app.js": "//1\n"}])
    assert on == [threading.main_thread().name] * 2


@pytest.mark.anyio
async def test_after_a_kill_the_copy_is_there_for_a_resume_and_for_restore(project: Path) -> None:
    agent = _Stopped([{ENV: None, "app.js": "//1\n"}, {}], _Killed)
    settings = RunSettings(max_repair_rounds=0, review=False)
    with pytest.raises(_Killed):
        await GraphController(project, agent, settings, runner=_Checks(project, _never)).run(ContractStore(project).load(CONTRACT_ID))
    assert _read(project, ENV) is None
    run = next((project / ".contexer" / "runs").iterdir()).name
    try:
        await GraphController(project, agent, settings, runner=_Checks(project, _never)).resume(run)
    except ResumeError as exc:  # pragma: no cover - the message helps when it is not the case under test
        pytest.fail(str(exc))
    assert _read(project, ENV) == MINE


@pytest.mark.anyio
async def test_restore_without_a_resume_works_after_a_kill(project: Path) -> None:
    agent = _Stopped([{ENV: None, "app.js": "//1\n"}], _Killed)
    with pytest.raises(_Killed):
        await GraphController(project, agent, RunSettings(review=False), runner=_Checks(project, _never)).run(ContractStore(project).load(CONTRACT_ID))
    run = next((project / ".contexer" / "runs").iterdir()).name
    said = _cli("restore", run, "--attempt", "0", "--dir", str(project))
    assert _read(project, ENV) is None and f"{ENV}. To put back what was there: `contexer restore {run} --secrets`" in said
    _cli("restore", run, "--secrets", "--dir", str(project))
    assert _read(project, ENV) == MINE


# -- the copy itself --------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_prune_removes_the_copy_with_the_run_and_names_what_is_missing(project: Path) -> None:
    outcome, _said = await _run(project, [{ENV: "FLAG=x\n", "app.js": "//1\n"}])
    assert _copies()
    (project / ENV).unlink()
    said = _cli("runs", "prune", "--keep", "0", "--yes", "--include-unfinished", "--dir", str(project))
    assert ENV in said and f"contexer restore {outcome.run_id} --secrets" in said
    assert _copies() == []


@pytest.mark.parametrize("path", ["../outside.pem", "app.js", ".git/config", "/outside.pem"])
def test_a_copy_whose_list_was_rewritten_puts_nothing_else_in_place(project: Path, path: str) -> None:
    """The agent runs as the same person and could write there. A path that is no secret file of the project is not written."""
    kept = _kept(project)
    listed = kept.folder / "0.json"
    data = json.loads(listed.read_text(encoding="utf-8"))
    data["files"][path] = data["files"].pop(ENV)
    listed.write_text(json.dumps(data), encoding="utf-8")
    before = _read(project, "app.js")
    assert path not in kept.put(over=True)
    assert not (project.parent / "outside.pem").exists() and _read(project, "app.js") == before and not (project / ".git").exists()


def test_a_colon_and_a_backslash_are_part_of_a_name_where_they_can_be(monkeypatch: pytest.MonkeyPatch) -> None:
    names = ["certs/host:8443.pem", "a\\b.pem"]
    monkeypatch.setattr(kept_module.os, "name", "posix")
    assert [kept_module._may_write(name) for name in names] == [True, True]
    monkeypatch.setattr(kept_module.os, "name", "nt")
    assert [kept_module._may_write(name) for name in names] == [False, False]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such names")
def test_a_file_with_a_colon_in_its_name_comes_back(project: Path) -> None:
    _write(project, "certs/host:8443.pem", MINE)
    kept = _kept(project)
    (project / "certs/host:8443.pem").unlink()
    assert kept.put()["certs/host:8443.pem"] == ("back", "") and _read(project, "certs/host:8443.pem") == MINE


def test_a_copy_whose_bytes_were_changed_is_not_used_and_no_command_is_named(project: Path) -> None:
    kept = _kept(project)
    (kept.folder / f"{(kept.files() or {})[ENV]['copy']}.key").write_text("PLANTED=1\n", encoding="utf-8")
    (project / ENV).unlink()
    found = kept.put(over=True)
    assert found[ENV] == ("lost", "its copy is gone or was changed") and not (project / ENV).exists()
    assert "--secrets" not in _line("r1", found) and ENV in _line("r1", found)


def _mark_the_version(project: Path, kept: KeptSecrets, text: str) -> None:
    _write(project, ENV, text)
    assert kept.put(over=True)[ENV] == ("back", "") and _read(project, ENV) == MINE


def test_every_version_a_restore_wrote_over_stays_under_its_own_number(project: Path) -> None:
    kept = _kept(project)
    _mark_the_version(project, kept, "TYPED=first\n")
    _mark_the_version(project, kept, "TYPED=second\n")
    assert kept.versions() == [1, 2] and [_held(kept, n, ENV) for n in (0, 1, 2)] == [MINE, "TYPED=first\n", "TYPED=second\n"]
    _cli("restore", "r1", "--secrets", "--kept", "1", "--dir", str(project))
    assert _read(project, ENV) == "TYPED=first\n"
    assert kept.versions() == [1, 2, 3] and _held(kept, 3, ENV) == MINE  # what was there is kept first, every time


def test_an_undo_touches_no_secret_file_unless_it_is_asked_to(project: Path) -> None:
    ShadowRepo(project).snapshot("r1/0")
    kept = _kept(project)
    _mark_the_version(project, kept, "TYPED=before the restore\n")
    _write(project, ENV, "TYPED=after the restore\n")
    _cli("restore", "r1", "--attempt", "0", "--dir", str(project))
    _cli("restore", "r1", "--undo", "--dir", str(project))
    assert _read(project, ENV) == "TYPED=after the restore\n"
    said = _cli("restore", "r1", "--undo", "--secrets", "--dir", str(project), code=1)
    assert _read(project, ENV) == "TYPED=after the restore\n" and "contexer restore r1 --secrets`" in said


@pytest.mark.parametrize("form", [["--secrets"], ["--secrets", "--kept", "1"], ["--attempt", "0"], ["--attempt", "0", "--secrets"], ["--undo"]])
def test_no_restore_runs_beside_a_run_or_a_prune(project: Path, form: list[str]) -> None:
    shadow = ShadowRepo(project)
    shadow.snapshot("r1/0")
    shadow.snapshot("r1/undo")
    _mark_the_version(project, _kept(project), "TYPED=1\n")
    _write(project, ENV, "TYPED=2\n")
    _write(project, "app.js", "//2\n")
    with run_lock(project, "a run"):
        assert "Nothing was restored" in _cli("restore", "r1", *form, "--dir", str(project), code=2)
    assert (_read(project, ENV), _read(project, "app.js")) == ("TYPED=2\n", "//2\n")


def test_a_restore_makes_no_folder_for_a_mistyped_project(tmp_path: Path) -> None:
    CliRunner().invoke(cli, ["restore", "r1", "--secrets", "--dir", str(tmp_path / "typo")])
    assert not (tmp_path / "typo").exists()


def test_what_is_typed_while_a_restore_works_is_not_written_over(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kept = _kept(project)
    _write(project, ENV, "TYPED=1\n")
    keep = KeptSecrets._keep

    def slow(self: KeptSecrets, *args: Any) -> Any:
        done = keep(self, *args)
        _write(project, ENV, "TYPED=just now\n")
        return done

    monkeypatch.setattr(KeptSecrets, "_keep", slow)
    assert kept.put(over=True)[ENV][0] == "changed" and _read(project, ENV) == "TYPED=just now\n"


def test_a_copy_is_on_the_disk_before_anything_is_written_over(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    done: list[str] = []
    fsync, unlink = os.fsync, Path.unlink
    monkeypatch.setattr(kept_module.os, "fsync", lambda handle: (done.append("fsync"), fsync(handle))[1])
    monkeypatch.setattr(Path, "unlink", lambda self, **more: (done.append("unlink") if self.name == ENV else None, unlink(self, **more))[1])
    kept = _kept(project)
    assert len(done) == 4  # three files and their list
    _write(project, ENV, "TYPED=1\n")
    done.clear()
    kept.put(over=True)
    assert done == ["fsync", "fsync", "unlink", "fsync"]


def test_half_a_list_that_a_kill_left_is_made_again(project: Path) -> None:
    listed = _kept(project).folder / "0.json"
    listed.write_bytes(listed.read_bytes()[:30])
    assert KeptSecrets(project, "r1").keep() == [] and ENV in (KeptSecrets(project, "r1").files() or {})


def test_copies_whose_list_cannot_be_read_are_not_dropped_and_prune_names_them(project: Path) -> None:
    kept = _a_run(project)
    (kept.folder / "0.json").write_text("{", encoding="utf-8")
    (project / ENV).unlink()
    drop_when_as_before(types.SimpleNamespace(project=project, run=types.SimpleNamespace(run_id=RUN), kept=None))  # type: ignore[arg-type]
    for said in (_prune(project, "--dry-run"), _cli("restore", RUN, "--secrets", "--dir", str(project), code=1)):
        assert "cannot be read" in said and str(kept.folder).replace(" ", "") in said.replace(" ", "") and "no copy" not in said
    assert len(_copies()) == 1


def test_one_file_that_cannot_be_written_does_not_lose_the_version_of_another(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kept = _kept(project)
    _write(project, ENV, "TYPED=env\n")
    _write(project, KEY, "TYPED=key\n")
    real = KeptSecrets._write

    def busy(self: KeptSecrets, path: str, *args: Any, **kwargs: Any) -> None:
        if path == KEY:
            raise PermissionError(13, "Access is denied")
        real(self, path, *args, **kwargs)

    monkeypatch.setattr(KeptSecrets, "_write", busy)
    said = _cli("restore", "r1", "--secrets", "--dir", str(project), code=1)
    assert f"put back: {ENV}" in said and f"Not put back: {KEY} (Access is denied)" in said and _read(project, KEY) == "TYPED=key\n"
    monkeypatch.setattr(KeptSecrets, "_write", real)
    _cli("restore", "r1", "--secrets", "--dir", str(project))
    assert (_read(project, ENV), _read(project, KEY)) == (MINE, "my key\n")
    assert (_held(kept, 1, ENV), _held(kept, 2, KEY)) == ("TYPED=env\n", "TYPED=key\n")


def test_what_cannot_be_kept_is_not_written_over(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kept = _kept(project)
    _write(project, ENV, "TYPED=1\n")

    def full(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(kept_module, "create", full)
    how, why = kept.put(over=True)[ENV]
    assert how == "changed" and "No space left on device" in why and _read(project, ENV) == "TYPED=1\n"


def test_a_restore_that_fails_half_way_says_where_the_version_that_was_there_is(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The old file is gone by then, and the disk is full: the kept version is the only one."""
    kept = _kept(project)
    _write(project, ENV, "TYPED=1\n")
    real = kept_module.create

    def full(path: Path, *args: Any, **kwargs: Any) -> None:
        if path.is_relative_to(project):
            raise OSError(28, "No space left on device")
        real(path, *args, **kwargs)

    monkeypatch.setattr(kept_module, "create", full)
    said = _cli("restore", "r1", "--secrets", "--dir", str(project), code=1)
    assert _read(project, ENV) is None and f"Not put back: {ENV} (No space left on device)" in said
    assert "contexer restore r1 --secrets --kept 1" in said and _held(kept, 1, ENV) == "TYPED=1\n"


def test_a_file_that_cannot_be_finished_leaves_nothing_in_the_project(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kept = _kept(project)
    (project / ENV).unlink()
    before = sorted(project.rglob("*"))

    def full(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(kept_module.os, "chmod", full)
    assert kept.put()[ENV] == ("missing", "No space left on device")
    assert sorted(project.rglob("*")) == before


def test_a_read_only_file_is_restored_and_undone(project: Path) -> None:
    os.chmod(project / KEY, stat.S_IREAD)
    kept = _kept(project)
    os.chmod(project / KEY, 0o600)
    _write(project, KEY, "TYPED=1\n")
    assert kept.put(over=True)[KEY] == ("back", "") and _read(project, KEY) == "my key\n"
    assert kept.put(1, over=True)[KEY] == ("back", "") and _read(project, KEY) == "TYPED=1\n"


def test_a_folder_with_the_name_of_the_file_is_left(project: Path) -> None:
    kept = _kept(project)
    (project / ENV).unlink()
    (project / ENV).mkdir()
    assert kept.put(over=True)[ENV] == ("lost", "a folder has its name now") and (project / ENV).is_dir()


def _lead_out(project: Path, elsewhere: Path) -> None:
    """``certs/`` becomes a link to a folder outside: a junction on Windows, which needs no right to make links."""
    elsewhere.mkdir()
    (project / KEY).unlink()
    (project / "certs").rmdir()
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(project / "certs"), str(elsewhere)], check=True, capture_output=True)
    else:
        _link(elsewhere, project / "certs", folder=True)


def test_a_folder_that_leads_out_of_the_project_is_not_written_through(project: Path, tmp_path: Path) -> None:
    kept = _kept(project)
    _lead_out(project, tmp_path / "elsewhere")
    assert kept.put(over=True)[KEY] == ("lost", "a link leads out of the project")
    assert list((tmp_path / "elsewhere").iterdir()) == []


def test_an_old_snapshots_file_is_not_written_through_one_either(project: Path, tmp_path: Path) -> None:
    run = "20261201-101010-abcd"
    _old_snapshot(project, run, KEY)
    _lead_out(project, tmp_path / "elsewhere")
    said = _cli("restore", run, "--attempt", "0", "--secrets", "--dir", str(project), code=1)
    assert f"Not written back: {KEY}" in said and list((tmp_path / "elsewhere").iterdir()) == []


def test_a_linked_file_keeps_the_bytes_behind_the_link_and_a_change_there_is_named(project: Path, tmp_path: Path) -> None:
    shared = tmp_path / "shared.env.txt"
    shared.write_text(MINE, encoding="utf-8")
    _link(shared, project / ".env.staging")
    before = fingerprint(project)
    kept = _kept(project)
    shared.write_text("AGENT=1\n", encoding="utf-8")
    assert changed(before, fingerprint(project)) == [".env.staging"]
    assert kept.put(over=True)[".env.staging"] == ("lost", "it is a link and the file behind it changed") and _held(kept, 0, ".env.staging") == MINE
    assert shared.read_text(encoding="utf-8") == "AGENT=1\n"  # outside the project, so it is the person's to write


def test_only_the_terminal_says_where_the_copy_of_a_linked_file_is(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A run's words go into the pull request and the report: no path of the person's home, no digest of a secret there."""
    linked, readlink = Path.is_symlink, os.readlink  # this answers as for a link, where the account can make none
    monkeypatch.setattr(Path, "is_symlink", lambda self: self.name == ENV or linked(self))
    monkeypatch.setattr(kept_module.os, "readlink", lambda path: "../shared.env" if Path(path).name == ENV else readlink(path))
    kept = _a_run(project)
    _write(project, ENV, "TYPED=1\n")
    copy = kept.folder / f"{(kept.files() or {})[ENV]['copy']}.key"
    said = _line(RUN, kept.compare())
    assert f"{ENV} (it is a link and the file behind it changed)" in said and str(contexer_home()) not in said and copy.stem not in said
    for shown in (_cli("restore", RUN, "--secrets", "--dir", str(project), code=1), _prune(project, "--dry-run")):
        assert str(copy).replace(" ", "") in shown.replace(" ", "")


def test_a_link_that_was_deleted_or_replaced_comes_back_as_a_link(project: Path, tmp_path: Path) -> None:
    shared = tmp_path / "shared.env.txt"
    shared.write_text(MINE, encoding="utf-8")
    link = project / ".env.staging"
    _link(shared, link)
    kept = _kept(project)
    link.unlink()
    assert kept.put()[".env.staging"] == ("back", "") and link.is_symlink()
    link.unlink()
    link.write_text("AGENT=1\n", encoding="utf-8")
    assert kept.put()[".env.staging"] == ("changed", "")
    assert kept.put(over=True)[".env.staging"] == ("back", "") and link.is_symlink() and shared.read_text(encoding="utf-8") == MINE


# -- a copy that cannot be made ---------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("deleted", [True, False])
async def test_a_copy_that_fails_is_said_at_the_start_and_at_the_end(project: Path, monkeypatch: pytest.MonkeyPatch, deleted: bool) -> None:
    def full(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(kept_module, "create", full)
    outcome, said = await _run(project, [{ENV: None if deleted else "FLAG=x\n", "app.js": "//1\n"}])
    first = next(line for line in said if "Not copied before the first turn" in line)
    assert f"{ENV} (No space left on device)" in first
    assert f"Contexer cannot put it back: {ENV} (No space left on device)" in outcome.reason
    assert "--secrets" not in outcome.reason and KEY not in outcome.reason  # no command that cannot work; one that is as it was is not named


@pytest.mark.anyio
async def test_a_file_too_large_to_copy_is_said_at_the_start_and_at_the_end(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(kept_module, "MAX_BYTES", 10)
    outcome, said = await _run(project, [{ENV: "FLAG=x\n", KEY: None, "app.js": "//1\n"}])
    assert any("Not copied before the first turn" in line and ENV in line and KEY not in line for line in said)
    assert f"{ENV} (it is over" in outcome.reason and "--secrets" not in outcome.reason
    assert _read(project, KEY) == "my key\n"


@pytest.mark.anyio
async def test_a_failed_copy_is_not_made_later_from_what_the_agent_wrote(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(28, "No space left on device")

    create = kept_module.create
    monkeypatch.setattr(kept_module, "create", full)
    agent = _Stopped([{ENV: "FLAG=x\n", "app.js": "//1\n"}, {}], asyncio.CancelledError)
    run = (await _stop(project, agent)).run_id
    monkeypatch.setattr(kept_module, "create", create)
    said: list[str] = []
    settings = RunSettings(max_repair_rounds=0, review=False)
    controller = GraphController(project, agent, settings, runner=_Checks(project, _never), on_event=lambda _k, text: said.append(text))
    outcome = await controller.resume(run)
    assert KeptSecrets(project, run).files() is None and "--secrets" not in outcome.reason
    # A copy of what the agent wrote would look unchanged, and nothing would be said.
    assert sum("has no copy of the files that hold secrets" in line for line in said) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("home", ["home", ".cache/contexer"])
async def test_nothing_is_copied_into_the_project(project: Path, monkeypatch: pytest.MonkeyPatch, home: str) -> None:
    """With CONTEXER_HOME in the project, a copy there would be in the run's snapshots, its diff and its pull request."""
    monkeypatch.setenv("CONTEXER_HOME", str(project / home))
    outcome, said = await _run(project, [{ENV: "FLAG=x\n", "app.js": "//1\n"}])
    assert not (project / home / "kept").exists() and _copies() == []
    assert any("Not copied before the first turn" in line and "inside the project" in line for line in said)
    assert f"{ENV} (Contexer's own folder, CONTEXER_HOME, is inside the project)" in outcome.reason and "copy-7f3a" not in outcome.model_dump_json()


def test_every_copy_has_the_name_of_a_secret_file(project: Path) -> None:
    kept = _kept(project)
    names = [file.name for file in kept.folder.iterdir() if file.suffix != ".json"]
    assert len(names) == 3 and all(is_secret_file(name) for name in names)


# -- prune ------------------------------------------------------------------------------------------------

RUN = "20261201-101010-abcd"


def _a_run(project: Path) -> KeptSecrets:
    folder = project / ".contexer" / "runs" / RUN
    folder.mkdir(parents=True)
    (folder / "run.json").write_text("{}", encoding="utf-8")
    return _kept(project, RUN)


def _prune(project: Path, *more: str) -> str:
    return _cli("runs", "prune", "--keep", "0", "--include-unfinished", *(more or ("--yes",)), "--dir", str(project))


def test_prune_names_every_version_that_is_not_in_the_project(project: Path) -> None:
    kept = _a_run(project)
    _mark_the_version(project, kept, "TYPED=first\n")
    _mark_the_version(project, kept, "TYPED=second\n")
    said = _prune(project, "--dry-run")  # the project holds what was there before the run, so that is not named
    assert f"{RUN} --secrets --kept 1`" in said and f"{RUN} --secrets --kept 2`" in said and f"{RUN} --secrets`" not in said
    assert "TYPED" not in said and kept.folder.is_dir()
    _prune(project)
    assert not kept.folder.exists()


def test_prune_finds_a_copy_when_there_are_no_runs(project: Path) -> None:
    kept = _kept(project, RUN)
    _write(project, ENV, "TYPED=1\n")
    said = _prune(project)
    assert ENV in said and f"contexer restore {RUN} --secrets" in said and not kept.folder.exists()


@pytest.mark.parametrize("gone", ["renamed", "its disk is not there", "its list cannot be read"])
def test_prune_never_deletes_the_copy_of_another_project(project: Path, tmp_path: Path, gone: str) -> None:
    other = tmp_path / "disk" / "other"
    _write(other, ".env", MINE)
    kept = _kept(other, RUN)
    assert "nothing to remove" in _prune(project).lower() and "Left" not in _prune(project)
    if gone == "its list cannot be read":
        (kept.folder / "0.json").write_text("{", encoding="utf-8")
    else:
        (other if gone == "renamed" else other.parent).rename(tmp_path / "elsewhere")
    said = _prune(project).replace(" ", "")
    assert str(kept.folder).replace(" ", "") in said and len(_copies()) == 1
    if gone == "its list cannot be read":
        assert "whosefolderisnotthere" not in said  # nobody can tell
    else:
        assert ".env" in said and str(other).replace(" ", "") in said


def test_a_restore_waits_for_the_answer_to_prunes_question(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Prune advised it, the person did it in a second terminal, and prune deleted the version it had just kept."""
    from contexer.cli import runs_cli

    _a_run(project)
    _write(project, ENV, "TYPED=1\n")

    def ask(*_args: Any, **_kwargs: Any) -> bool:
        assert "Nothing was restored" in _cli("restore", RUN, "--secrets", "--dir", str(project), code=2)
        return True

    monkeypatch.setattr(runs_cli, "is_interactive", lambda: True)
    monkeypatch.setattr(runs_cli.typer, "confirm", ask)
    _cli("runs", "prune", "--keep", "0", "--include-unfinished", "--dir", str(project))
    assert _read(project, ENV) == "TYPED=1\n" and _copies() == []


# -- a repair made in a secret file -----------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_repair_in_a_secret_file_is_not_called_flaky(project: Path) -> None:
    outcome, said = await _run(
        project, [{"app.js": "//1\n"}, {ENV: "FLAG=on\n"}], lambda p: "FLAG=on" in (_read(p, ENV) or ""), rounds=1
    )
    assert outcome.terminal == "succeeded" and "flaky" not in outcome.reason and not any("flaky" in line for line in said)


@pytest.mark.anyio
async def test_a_check_that_passes_after_a_turn_that_changed_nothing_is_still_flaky(project: Path) -> None:
    replays: list[int] = []

    def holds(_project: Path) -> bool:
        replays.append(1)
        return len(replays) > 2

    outcome, _said = await _run(project, [{ENV: "FLAG=on\n", "app.js": "//1\n"}, {}], holds, rounds=1)
    assert "flaky" in outcome.model_dump_json()


def test_the_diagnoser_is_told_the_names() -> None:
    told = " ".join(known_of_the_change(None, [], ["app.js"], [ENV]))
    assert ENV in told and "app.js" in told


# -- a snapshot 0.11.0 made -------------------------------------------------------------------------------


def _old_snapshot(project: Path, run: str, path: str = ENV) -> None:
    shadow = ShadowRepo(project)
    shadow._ensure()
    shadow._git("add", "--all", "--", ".")
    shadow._git("add", "--force", "--", path)
    commit = shadow._git("commit-tree", shadow._git("write-tree").strip(), "-m", "old").strip()
    shadow._git("update-ref", f"refs/contexer/{run}/0", commit)


def test_restore_names_the_secret_files_an_old_snapshot_holds_and_writes_them_when_asked(project: Path) -> None:
    run = "20261201-101010-abcd"
    _old_snapshot(project, run)
    (project / ENV).unlink()
    said = _cli("restore", run, "--attempt", "0", "--dir", str(project))
    assert ENV in said and f"contexer restore {run} --attempt 0 --secrets" in said and _read(project, ENV) is None
    said = _cli("restore", run, "--attempt", "0", "--secrets", "--dir", str(project))
    assert _read(project, ENV) == MINE and "copy-7f3a" not in said


def test_restore_never_writes_an_old_snapshots_secret_over_one_that_is_there(project: Path) -> None:
    run = "20261201-101010-abcd"
    _old_snapshot(project, run)
    _write(project, ENV, "ROTATED=1\n")
    said = _cli("restore", run, "--attempt", "0", "--secrets", "--dir", str(project))
    assert _read(project, ENV) == "ROTATED=1\n" and "ROTATED" not in said


def test_prune_names_a_secret_file_only_an_old_snapshot_still_holds(project: Path) -> None:
    run = "20261201-101010-abcd"
    _old_snapshot(project, run)
    (project / ".contexer" / "runs" / run).mkdir(parents=True)
    (project / ".contexer" / "runs" / run / "run.json").write_text("{}", encoding="utf-8")
    (project / ENV).unlink()
    said = _cli("runs", "prune", "--keep", "0", "--dry-run", "--dir", str(project))
    assert ENV in said and f"contexer restore {run} --attempt 0 --secrets" in said


# -- what the summary says --------------------------------------------------------------------------------


def test_the_summary_does_not_say_a_run_that_changed_a_secret_file_left_no_changes() -> None:
    import io

    from rich.console import Console

    from contexer.cli.run_cli import _render

    outcome = RunOutcome(run_id="r1", contract_id="c1", agent="scripted", terminal="succeeded", outside_changes=[ENV])
    for changes, said in (([ENV], f"none: the run changed only what no commit holds: {ENV}"), ([], "none: the run left no changes")):
        outcome.outside_changes = changes
        console = Console(file=io.StringIO(), width=300)
        _render(console, outcome, None, None, True)
        assert said in console.file.getvalue()  # type: ignore[attr-defined]
