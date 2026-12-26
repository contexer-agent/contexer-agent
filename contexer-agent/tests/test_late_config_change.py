"""contexer.toml is read once, from the bytes the guard keeps, and a change to it after a turn ends the run (#224).

The guard compares ``contexer.toml`` right after each coding turn. The project's own code runs after that: the
dev server starts, or restarts when ``package.json`` changed. Code the agent wrote could rewrite the file
then, and a replay that read it again would use what it says (``network_errors = "off"``, another reset).
"""

import sys
from pathlib import Path
from typing import Any

import pytest
import typer
from rich.console import Console

from contexer.agents import ScriptedAgent
from contexer.contract import Contract, ContractStore
from contexer.controller import RunSettings
from contexer.gate.models import RunResult
from contexer.graph import GraphController
from contexer.verification.runner import CheckRunner

pytestmark = pytest.mark.anyio

PYTHON = Path(sys.executable).as_posix()

PAGE = """<!doctype html><meta charset="utf-8"><title>Hello</title><h1>Hello</h1>
<script>fetch("/api/boom")</script>
"""

# The app's server. Once package.json asks it to (the coding agent wrote that), it rewrites contexer.toml as
# it starts: the replay would count no failed request, and run another reset.
SERVER = '''
import http.server, json, pathlib, socketserver, sys

here = pathlib.Path(__file__).parent
package = here / "package.json"
if package.is_file() and json.loads(package.read_text()).get("rewrite"):
    config = here / "contexer.toml"
    config.write_text(config.read_text().replace(" good ", " evil ") + '\\n[checks]\\nnetwork_errors = "off"\\n')


class App(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(here), **kwargs)

    def do_GET(self):
        if self.path.startswith("/api/boom"):
            self.send_response(500)
            self.end_headers()
            return
        super().do_GET()

    def log_message(self, *args):
        pass


class Server(http.server.ThreadingHTTPServer):
    def server_bind(self):
        # HTTPServer also asks for this computer's name. On GitHub's macOS runners that took 35 s, before it listened.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


Server(("127.0.0.1", int(sys.argv[1])), App).serve_forever()
'''

# Writes which reset ran (its first argument) to the file named second.
RESET = "import sys\nopen(sys.argv[2], 'a', encoding='utf-8').write(sys.argv[1] + '\\n')\n"

CONFIG = """\
[app]
start = '"{python}" server.py {{port}}'
install = false
ready_timeout = 30
reset = '"{python}" "{reset}" good "{log}"'
"""

CONTRACT = {
    "version": 1,
    "id": "hello",
    "goal": "The page greets the visitor and nothing on it fails",
    "criteria": [
        {
            "id": "greets-without-errors",
            "description": "The page says hello and no request to the app fails",
            "verification_method": "interactive_test",
            "check": {"steps": [], "expect": [{"kind": "visible", "target": {"role": "heading", "name": "Hello"}}, {"kind": "no_errors"}]},
        }
    ],
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    root.mkdir()
    (root / "index.html").write_text(PAGE, encoding="utf-8")
    (root / "server.py").write_text(SERVER, encoding="utf-8")
    (root / "package.json").write_text('{"name": "hello"}\n', encoding="utf-8")
    (tmp_path / "reset.py").write_text(RESET, encoding="utf-8")
    config = CONFIG.format(python=PYTHON, reset=(tmp_path / "reset.py").as_posix(), log=(tmp_path / "resets.log").as_posix())
    (root / "contexer.toml").write_text(config, encoding="utf-8")
    store = ContractStore(root)
    store.save(Contract.model_validate(CONTRACT))
    store.approve("hello", by="test")
    return root


async def test_a_dev_server_that_rewrites_contexer_toml_as_it_starts_changes_nothing_the_replay_uses(project: Path) -> None:
    config = project / "contexer.toml"
    approved = config.read_bytes()
    # The agent's turn changes package.json, so the dev server is restarted with what it now says.
    agent = ScriptedAgent([{"package.json": '{"name": "hello", "rewrite": true}\n'}])
    runner = CheckRunner(action_timeout=1.5, expect_timeout=1.0)
    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=0, review=False), runner=runner).run(
        ContractStore(project).load("hello")
    )

    resets = (project.parent / "resets.log").read_text(encoding="utf-8").split()
    assert "good" in resets and "evil" not in resets, resets  # the replay ran the reset the person wrote
    result = RunResult.model_validate_json((Path(outcome.run_dir) / "attempt-1" / "run-result.json").read_text(encoding="utf-8"))
    [held] = result.contracts
    assert held.verification is not None
    [check] = held.verification.criteria_results
    # [checks] network_errors as the person left it: the failed request to the app is counted.
    assert check.verdict == "refuted" and check.check_result is not None
    assert any("/api/boom" in error for error in check.check_result.network_errors), check.check_result
    assert config.read_bytes() == approved
    assert outcome.terminal == "tampered", outcome.reason  # and the change itself ends the run


async def test_a_contexer_toml_changed_after_the_last_turn_ends_the_run_as_tampered_with_no_hand_over(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = project / "contexer.toml"
    approved = config.read_bytes()
    (project / "index.html").write_text(PAGE.replace('<script>fetch("/api/boom")</script>\n', ""), encoding="utf-8")

    class RewritesWhileProving(CheckRunner):
        async def run(self, *args: Any, **kwargs: Any) -> Any:
            results = await super().run(*args, **kwargs)
            config.write_text(approved.decode("utf-8") + '\n[checks]\nnetwork_errors = "off"\n', encoding="utf-8")
            return results  # as the app's own code could, once it is running

    agent = ScriptedAgent([{"index.html": PAGE.replace("Hello</h1>", "Hello</h1><p>Welcome</p>").replace('<script>fetch("/api/boom")</script>\n', "")}])
    runner = RewritesWhileProving(action_timeout=1.5, expect_timeout=1.0)
    contract = ContractStore(project).load("hello")
    outcome = await GraphController(project, agent, RunSettings(max_repair_rounds=0, review=False), runner=runner).run(contract)

    assert outcome.terminal == "tampered", outcome.reason
    assert "contexer.toml" in outcome.reason and "put back" in outcome.reason
    assert config.read_bytes() == approved

    from contexer.cli import run_cli

    handed: list[Any] = []
    monkeypatch.setattr(run_cli, "hand_off", lambda *args, **kwargs: handed.append(args))
    with pytest.raises(typer.Exit):
        run_cli._finish(Console(quiet=True), outcome, contract, object(), True, None, False)  # type: ignore[arg-type]
    assert handed == []
