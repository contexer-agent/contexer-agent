"""Of the project's ``.env`` a coding agent gets the key of its own model's provider and no key of the app (#448).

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
from contexer.agents.opencode_agent import opencode_env
from contexer.config import project as project_config
from contexer.config.project import load_project_env
from contexer.controller import RunSettings
from contexer.graph import GraphController
from contexer.procutil import child_env
from tests.loop_helpers import RecordingAgent, contract, copy_todo, fast_runner

OF_THE_APP = ("STRIPE_API_KEY", "RESEND_API_KEY", "TWILIO_AUTH_TOKEN", "CLERK_ORG_ID", "CLOUDFLARE_API_KEY", "X_API_KEY", "OPEN_WEATHER_API_KEY")
OF_A_PROVIDER = [
    ("anthropic", "ANTHROPIC_API_KEY"), ("anthropic", "ANTHROPIC_AUTH_TOKEN"), ("openai", "OPENAI_ORG_ID"), ("azure", "AZURE_OPENAI_API_KEY"),
    ("azure", "AZURE_API_KEY"), ("novita-ai", "NOVITA_API_KEY"), ("togetherai", "TOGETHER_API_KEY"), ("google", "GEMINI_API_KEY"), ("xai", "XAI_API_KEY"),
    ("google", "GOOGLE_GENERATIVE_AI_API_KEY"), ("zai", "ZHIPU_API_KEY"), ("vercel", "AI_GATEWAY_API_KEY"), ("cloudflare-workers-ai", "CLOUDFLARE_API_KEY"),
    (None, "OPENAI_API_KEY"), (None, "AZURE_OPENAI_API_KEY"), (None, "CODEX_API_KEY"),  # Codex: a provider in its own settings
]  # fmt: skip
OF_AWS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN")
FILE = "made-up-of-the-file-0123456789"


@pytest.fixture(autouse=True)
def _nothing_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_config, "_env_loaded", set())
    monkeypatch.setattr(project_config, "_APP_VALUES", {})
    monkeypatch.setattr(project_config, "_GIVEN", {})
    for name in (*OF_THE_APP, *(name for _, name in OF_A_PROVIDER), *OF_AWS, "CORP_API_KEY", "OPENCODE_CONFIG", "OPENCODE_CONFIG_CONTENT", "AWS_REGION", "CLAUDE_CODE_USE_BEDROCK", project_config.FROM_A_FILE):
        monkeypatch.delenv(name, raising=False)


def _env(folder: Path, names: tuple[str, ...], value: str = FILE) -> None:
    (folder / ".env").write_text("".join(f"{name}={value}\n" for name in names), encoding="utf-8")
    load_project_env(folder)


@pytest.mark.parametrize("name", [*OF_THE_APP, *OF_AWS, "CONTEXER_TEST_PASSWORD"])
def test_a_key_of_the_app_in_env_does_not_reach_the_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.delenv(name, raising=False)
    _env(tmp_path, (name,))
    assert name in os.environ
    for provider in (None, "anthropic", "azure", "xai", "openai", "opencode"):
        assert name not in agent_env(provider)


@pytest.mark.parametrize(("provider", "name"), OF_A_PROVIDER)
def test_the_key_of_the_agents_own_provider_does(tmp_path: Path, provider: str | None, name: str) -> None:
    _env(tmp_path, (name,))
    assert agent_env(provider)[name] == FILE


def test_the_key_of_another_provider_does_not(tmp_path: Path) -> None:
    """An app that asks a model itself has a live and a test key for it too."""
    _env(tmp_path, ("OPENAI_API_KEY", "AZURE_API_KEY"))
    assert "OPENAI_API_KEY" not in agent_env("azure") and "AZURE_API_KEY" not in agent_env("openai")
    assert "OPENAI_API_KEY" not in opencode_env("azure/a-deployment") and "OPENAI_API_KEY" in opencode_env("openai/a-model")


@pytest.mark.parametrize("where", ["project", "person", "variable"])
def test_a_name_the_configuration_of_opencode_refers_to_does(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str) -> None:
    folder = tmp_path / "app"
    folder.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    config = '{"provider": {"corp": {"options": {"apiKey": "{env:CORP_API_KEY}"}}}}'
    if where == "variable":
        monkeypatch.setenv("OPENCODE_CONFIG_CONTENT", config)
    else:
        file = folder / "opencode.json" if where == "project" else tmp_path / "config" / "opencode" / "opencode.jsonc"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(config, encoding="utf-8")
    _env(folder, ("CORP_API_KEY", "STRIPE_API_KEY"))
    env = opencode_env("own/a-model", None, folder)
    assert env["CORP_API_KEY"] == FILE and "STRIPE_API_KEY" not in env


@pytest.mark.parametrize("name", [*OF_THE_APP, *OF_AWS])
def test_an_exported_key_reaches_it_whatever_the_file_says(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setenv(name, "exported")
    _env(tmp_path, (name,))
    assert agent_env()[name] == "exported"


def test_the_aws_names_are_for_an_agent_that_uses_bedrock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _env(tmp_path, OF_AWS)
    assert set(OF_AWS) <= opencode_env("amazon-bedrock/some-model").keys()
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "0")
    assert not set(OF_AWS) & agent_env("anthropic").keys()
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    assert set(OF_AWS) <= agent_env("anthropic").keys() and not set(OF_AWS) & agent_env("azure").keys()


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


def test_it_gives_the_app_a_key_that_was_exported_after_the_mark(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _env(tmp_path, ("OPENAI_API_KEY",))
    _as_the_agents_child(monkeypatch)
    assert FILE not in os.environ[project_config.FROM_A_FILE]
    monkeypatch.setenv("OPENAI_API_KEY", "exported-in-this-shell")
    load_project_env(tmp_path)
    assert child_env()["OPENAI_API_KEY"] == "exported-in-this-shell"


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


SAID = [
    (None, "Missing environment variable: `CORP_API_KEY`.", ["CORP_API_KEY"]),
    ("corp-ai", "ProviderModelNotFoundError", []),  # its key is there
    ("own", "Model not found: own/a-model", ["CORP_API_KEY", "STRIPE_API_KEY"]),
    ("anthropic", "Could not load credentials from any providers", ["AWS_ACCESS_KEY_ID"]),
    ("anthropic", "Invalid API key · Please run /login", []),  # exporting STRIPE_API_KEY would not help, and would undo #448
    ("own", "API Error: 429 rate limit exceeded for this API key", []),
    ("own", "Stopped after 403 seconds", []),
    ("own", "", []),
]


@pytest.mark.parametrize(("provider", "said", "names"), SAID)
def test_when_a_name_that_was_not_given_is_said(tmp_path: Path, provider: str | None, said: str, names: list[str]) -> None:
    _env(tmp_path, ("CORP_API_KEY", "STRIPE_API_KEY") + (("AWS_ACCESS_KEY_ID",) if provider == "anthropic" else ()))
    told = project_config.keys_hint(said, provider)
    assert [name for name in ("AWS_ACCESS_KEY_ID", "CORP_API_KEY", "STRIPE_API_KEY") if name in told] == names
    assert bool(told) is bool(names) and FILE not in told


@pytest.mark.anyio
async def test_a_run_whose_agent_could_not_sign_in_says_which_names_it_was_not_given(tmp_path: Path) -> None:
    class _NoKey(RecordingAgent):
        async def run_turn(self, workdir: Path, prompt: str, **kwargs: Any) -> Any:
            return AgentTurn(status="failed", session_id="ses_1", error="Missing environment variable: MYOWN_API_KEY", duration_seconds=1.0)

    project = copy_todo(tmp_path)
    _env(project, ("MYOWN_API_KEY",))
    outcome = await GraphController(project, _NoKey([]), RunSettings(max_repair_rounds=0, review=False, plan=False), runner=fast_runner()).run(contract(project))
    assert outcome.reason == (
        "The coding agent did not complete: Missing environment variable: MYOWN_API_KEY. Of .env, a coding agent gets only the key of its "
        "model's provider. Not given: MYOWN_API_KEY. If the agent needs one, export it."
    )
