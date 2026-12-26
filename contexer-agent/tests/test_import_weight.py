"""What `contexer mcp` and `contexer hook stop` load before they can answer.

Neither calls a model: one serves approved checks to a coding agent, the other replays them when the agent
stops. A coding agent starts the first once per session and its harness runs the second at every stop, so
the time to import them is paid each time. LangChain alone is several seconds of it on a small machine.
Each module is imported in an interpreter of its own, because this test process has LangChain loaded.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
# The packages that only a model call needs. `langsmith` comes with `langchain_core`.
MODEL_PACKAGES = ("langchain_core", "langgraph", "langchain_openai", "langchain_anthropic", "langsmith")

LOADED = """
import importlib, json, sys
importlib.import_module(sys.argv[1])
print(json.dumps(sorted(sys.modules)))
"""


def loaded_by(module: str) -> list[str]:
    """Every module in `sys.modules` once ``module`` is imported in a fresh interpreter."""
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    done = subprocess.run([sys.executable, "-c", LOADED, module], capture_output=True, text=True, env=env, timeout=180)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("module", ["contexer.integrations.mcp_server", "contexer.integrations.stop_hook"])
def test_a_command_that_calls_no_model_does_not_load_the_model_packages(module: str) -> None:
    loaded = loaded_by(module)

    assert module in loaded  # the import happened, so the list below means something
    heavy = sorted({name.split(".")[0] for name in loaded} & set(MODEL_PACKAGES))
    assert heavy == [], f"importing {module} loaded {heavy}"


@pytest.mark.parametrize(
    ("package", "home", "names"),
    [
        ("contexer.crew", "contexer.crew.base", ["AgentResult", "AgentSpec", "AgentStatus", "run_agent"]),
        ("contexer.controller", "contexer.controller.models", ["Attempt", "Engine", "RunOutcome", "RunSettings", "TerminalState"]),
    ],
)
def test_a_package_that_loads_its_names_late_still_gives_every_one(package: str, home: str, names: list[str]) -> None:
    """Late does not mean gone: what the package exported is there when asked for, and is the same object."""
    late, defined = importlib.import_module(package), importlib.import_module(home)

    assert sorted(late.__all__) == names
    for name in names:
        assert getattr(late, name) is getattr(defined, name)
    assert set(names) <= set(dir(late))
    assert not hasattr(late, "no_such_name")  # and a name it never had is still an AttributeError


def test_a_run_outcome_still_builds_with_its_review_and_triage_types() -> None:
    """`RunOutcome` is made of types from `crew/`: taken from the package, it validates and writes them as before."""
    from contexer.controller import RunOutcome

    outcome = RunOutcome.model_validate(
        {
            "run_id": "r1",
            "contract_id": "c1",
            "agent": "scripted",
            "terminal": "succeeded",
            "review": [{"file": "app.js", "line": 3, "explanation": "the count is never updated"}],
            "triage": [],
        }
    )

    assert outcome.review[0].explanation == "the count is never updated"
    assert type(outcome.review[0]).__module__ == "contexer.crew.reviewer"
    assert RunOutcome.model_validate_json(outcome.model_dump_json()) == outcome


# -- the commands themselves: `contexer mcp` and `contexer hook` load only their own command -----------------

STARTED_AS = """
import json, sys
sys.argv = ["contexer", *sys.argv[1:]]
from contexer.cli import app
import typer
commands = sorted(typer.main.get_command(app).commands)
print(json.dumps({"commands": commands, "modules": sorted(sys.modules)}))
"""


def started_as(*argv: str) -> dict[str, list[str]]:
    """The commands registered and the modules loaded when the process was started as ``contexer <argv>``."""
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    done = subprocess.run([sys.executable, "-c", STARTED_AS, *argv], capture_output=True, text=True, env=env, timeout=180)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize(("argv", "command"), [(["hook", "stop"], "hook"), (["mcp", "--dir", "."], "mcp")])
def test_a_command_a_coding_agent_starts_is_registered_alone_and_loads_no_model_package(argv: list[str], command: str) -> None:
    """The modules were light and the command was not: `contexer.cli` imported `run`, `test` and `issue` first."""
    seen = started_as(*argv)

    assert seen["commands"] == [command]
    heavy = sorted({name.split(".")[0] for name in seen["modules"]} & set(MODEL_PACKAGES))
    assert heavy == [], f"`contexer {' '.join(argv)}` loaded {heavy}"
    assert "contexer.cli.run_cli" not in seen["modules"] and "contexer.cli.test_cli" not in seen["modules"]


@pytest.mark.parametrize("argv", [[], ["--help"], ["run", "a goal"], ["--version"], ["doctor"]])
def test_every_other_start_registers_every_command(argv: list[str]) -> None:
    commands = started_as(*argv)["commands"]
    assert {"run", "verify", "replay", "mcp", "hook", "issue", "setup", "doctor", "test", "runs"} <= set(commands)


@pytest.mark.parametrize("argv", [["mcp", "--help"], ["hook", "stop", "--help"]])
def test_the_command_registered_alone_still_answers(argv: list[str]) -> None:
    env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONIOENCODING": "utf-8"}
    done = subprocess.run([sys.executable, "-m", "contexer", *argv], capture_output=True, text=True, encoding="utf-8", env=env, timeout=180)
    assert done.returncode == 0, done.stderr
    assert "Usage" in done.stdout and "--dir" in done.stdout
