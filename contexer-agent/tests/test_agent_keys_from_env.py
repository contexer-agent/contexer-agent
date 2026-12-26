"""Of the project's ``.env`` a coding agent gets the keys of model providers and no key of the app (#448).

The agent types ``npm run dev`` and ``npm test``, and a variable that is set wins over a file. So a live
``STRIPE_API_KEY`` of ``.env`` was used although ``.env.local`` holds a test key.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from contexer.agents import AgentTurn
from contexer.agents.claude_code import agent_env
from contexer.config import project as project_config
from contexer.config.project import load_project_env
from contexer.controller import RunSettings
from contexer.graph import GraphController
from contexer.procutil import child_env
from tests.loop_helpers import RecordingAgent, contract, copy_todo, fast_runner

OF_THE_APP = ("STRIPE_API_KEY", "RESEND_API_KEY", "TWILIO_AUTH_TOKEN", "CLERK_ORG_ID", "CLOUDFLARE_API_KEY")
OF_A_PROVIDER = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "OPENAI_ORG_ID", "AZURE_OPENAI_API_KEY", "ZHIPU_API_KEY", "CODEX_API_KEY")
OF_AWS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")
FILE = "made-up-of-the-file-0123456789"


@pytest.fixture(autouse=True)
def _nothing_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_config, "_env_loaded", set())
    monkeypatch.setattr(project_config, "_APP_VALUES", {})
    monkeypatch.setattr(project_config, "_GIVEN", {})
    for name in (*OF_THE_APP, *OF_A_PROVIDER, *OF_AWS, "AWS_REGION", "CLAUDE_CODE_USE_BEDROCK", project_config.FROM_A_FILE):
        monkeypatch.delenv(name, raising=False)


def _env(folder: Path, names: tuple[str, ...], value: str = FILE) -> None:
    (folder / ".env").write_text("".join(f"{name}={value}\n" for name in names), encoding="utf-8")
    load_project_env(folder)


@pytest.mark.parametrize("name", [*OF_THE_APP, *OF_AWS])
def test_a_key_of_the_app_in_env_does_not_reach_the_agent(tmp_path: Path, name: str) -> None:
    _env(tmp_path, (name,))
    assert name not in agent_env()


@pytest.mark.parametrize("name", OF_A_PROVIDER)
def test_a_key_of_a_model_provider_in_env_does(tmp_path: Path, name: str) -> None:
    _env(tmp_path, (name,))
    assert agent_env()[name] == FILE


@pytest.mark.parametrize("name", [*OF_THE_APP, *OF_AWS])
def test_an_exported_key_reaches_it_whatever_the_file_says(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setenv(name, "exported")
    _env(tmp_path, (name,))
    assert agent_env()[name] == "exported"


def test_the_aws_names_are_for_an_agent_that_uses_bedrock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _env(tmp_path, OF_AWS)
    assert set(OF_AWS) <= agent_env("amazon-bedrock/some-model").keys()
    assert not set(OF_AWS) & agent_env("azure/some-model").keys()
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "0")
    assert not set(OF_AWS) & agent_env().keys()
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    assert set(OF_AWS) <= agent_env().keys()


READS_LOCAL_FIRST = (
    "import os, pathlib\n"
    "for file in ('.env.local', '.env'):\n"
    "    for line in pathlib.Path(file).read_text(encoding='utf-8').split():\n"
    "        name, _, value = line.partition('=')\n"
    "        os.environ.setdefault(name, value)\n"
    "print(os.environ['STRIPE_API_KEY'])\n"
)


def test_a_command_the_agent_types_uses_the_key_of_the_file_that_counts(tmp_path: Path) -> None:
    _env(tmp_path, ("STRIPE_API_KEY",), "made-up-live")
    (tmp_path / ".env.local").write_text("STRIPE_API_KEY=made-up-test\n", encoding="utf-8")
    (tmp_path / "app.py").write_text(READS_LOCAL_FIRST, encoding="utf-8")
    ran = subprocess.run([sys.executable, "app.py"], cwd=tmp_path, env=agent_env(), capture_output=True, text=True, timeout=60)
    assert ran.stdout.strip() == "made-up-test", ran.stderr


# -- a Contexer that the agent starts (the stop hook, the MCP server) ------------------------------------------


def _as_the_agents_child(monkeypatch: pytest.MonkeyPatch) -> None:
    given = agent_env()
    for name in set(os.environ) - given.keys():
        monkeypatch.delenv(name)
    for name, value in given.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(project_config, "_env_loaded", set())
    monkeypatch.setattr(project_config, "_APP_VALUES", {})
    monkeypatch.setattr(project_config, "_GIVEN", {})


def test_it_gives_the_app_no_key_that_came_from_a_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _env(tmp_path, ("OPENAI_API_KEY",))
    _as_the_agents_child(monkeypatch)
    assert os.environ["OPENAI_API_KEY"] == FILE
    assert "OPENAI_API_KEY" not in child_env()  # before the file is read here
    load_project_env(tmp_path)
    assert "OPENAI_API_KEY" not in child_env() and project_config.FROM_A_FILE not in child_env()
    assert agent_env()["OPENAI_API_KEY"] == FILE


def test_it_gives_the_app_an_exported_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", FILE)  # the same value as the file: `set -a; . .env`, direnv
    _env(tmp_path, ("OPENAI_API_KEY",))
    _as_the_agents_child(monkeypatch)
    load_project_env(tmp_path)
    assert child_env()["OPENAI_API_KEY"] == FILE


def test_a_file_cannot_say_which_names_came_from_a_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "exported")
    (tmp_path / ".env").write_text(f"{project_config.FROM_A_FILE}=OPENAI_API_KEY\n", encoding="utf-8")
    load_project_env(tmp_path)
    assert project_config.FROM_A_FILE not in os.environ
    assert child_env()["OPENAI_API_KEY"] == "exported"


# -- the person is told ---------------------------------------------------------------------------------------


def test_the_names_that_were_not_given_are_known_and_no_value(tmp_path: Path) -> None:
    _env(tmp_path, ("STRIPE_API_KEY", "OPENAI_API_KEY"))
    said = project_config.keys_hint("API Error: 401 invalid x-api-key")
    assert "STRIPE_API_KEY" in said and "OPENAI_API_KEY" not in said and FILE not in said


def test_nothing_is_said_when_nothing_was_held_back(tmp_path: Path) -> None:
    _env(tmp_path, ("OPENAI_API_KEY",))
    assert project_config.keys_hint("API Error: 401 invalid x-api-key") == ""


@pytest.mark.parametrize("said", ["API Error: 429 rate limit exceeded", "no result from claude (exit code 1)", "the model does not exist", ""])
def test_nothing_is_said_of_keys_when_the_agent_failed_for_another_reason(tmp_path: Path, said: str) -> None:
    _env(tmp_path, ("STRIPE_API_KEY",))
    assert project_config.keys_hint(said) == ""


@pytest.mark.anyio
async def test_a_run_whose_agent_could_not_sign_in_says_which_names_it_was_not_given(tmp_path: Path) -> None:
    class _NoKey(RecordingAgent):
        async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
            return AgentTurn(status="failed", session_id="ses_1", error="API key is missing for the provider my-own", duration_seconds=1.0)

    project = copy_todo(tmp_path)
    _env(project, ("MYOWN_API_KEY",))
    outcome = await GraphController(project, _NoKey([]), RunSettings(max_repair_rounds=0, review=False, plan=False), runner=fast_runner()).run(contract(project))
    assert outcome.reason == (
        "The coding agent did not complete: API key is missing for the provider my-own. Of .env, a coding agent gets only the keys of model "
        "providers. Not given: MYOWN_API_KEY. If it needs one, export it."
    )
