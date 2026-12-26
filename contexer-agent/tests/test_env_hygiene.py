"""What the code a coding agent wrote can see and change in Contexer's own environment.

Contexer runs the app the agent just edited: its install scripts, its dev server, its reset command.
Those get no repository token, as the agent itself gets none. And the project's ``.env`` is read once:
the agent can write that file, and must not be able to set variables for Contexer in the middle of a run.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from contexer.appserver.devserver import DevServer
from contexer.appserver.reset import run_reset
from contexer.config import project as project_config
from contexer.config.project import AppSettings, given_to_the_app, load_project_env
from contexer.procutil import REPOSITORY_TOKENS
from tests.loop_helpers import passed_env

TOKENS = {"GITHUB_TOKEN": "ghx-repo-token", "GH_TOKEN": "ghx-cli-token", "CONTEXER_GITHUB_TOKEN": "ghx-contexer"}


def test_the_environment_for_the_apps_own_processes_has_no_repository_token(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in TOKENS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("DATABASE_URL", "postgres://local/dev")
    env = passed_env()
    assert not (set(env) & REPOSITORY_TOKENS) and set(TOKENS) <= REPOSITORY_TOKENS
    assert env["DATABASE_URL"] == "postgres://local/dev"  # the app's own settings stay
    # What a project sets on purpose in [app] env is the project's choice.
    assert passed_env({"GITHUB_TOKEN": "explicit"})["GITHUB_TOKEN"] == "explicit"


def test_the_app_is_not_told_where_the_runner_reads_the_next_steps_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Written to, these set the environment, the PATH and the outputs of an Actions job's later steps."""
    files = ("GITHUB_ENV", "GITHUB_PATH", "GITHUB_OUTPUT", "GITHUB_STATE", "GITHUB_STEP_SUMMARY")
    for name in (*files, "GITHUB_REF_NAME"):
        monkeypatch.setenv(name, "x")
    env = passed_env()
    assert not set(env) & set(files) and env["GITHUB_REF_NAME"] == "x"  # what only describes the run stays


def test_the_dev_server_and_the_install_get_that_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in TOKENS.items():
        monkeypatch.setenv(name, value)
    server = DevServer.__new__(DevServer)
    server.plan = SimpleNamespace(env={"PORT": "5173"})  # type: ignore[assignment]
    env = server._env()
    assert not (set(env) & REPOSITORY_TOKENS)
    assert env["PORT"] == "5173" and env["CI"]  # CI is set, to whatever the machine already says (Actions: "true")


def test_the_reset_command_gets_that_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in TOKENS.items():
        monkeypatch.setenv(name, value)
    (tmp_path / "probe.py").write_text(
        "import os, sys\nsys.exit(1 if any(os.environ.get(n) for n in ('GITHUB_TOKEN', 'GH_TOKEN', 'CONTEXER_GITHUB_TOKEN')) else 0)\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CONTEXER_TEST_PYTHON", sys.executable)
    command = '"%CONTEXER_TEST_PYTHON%" probe.py' if sys.platform == "win32" else '"$CONTEXER_TEST_PYTHON" probe.py'
    assert run_reset(command, tmp_path) is None  # exit 0: no token was there to see


# -- keys saved by `contexer setup` (SEC-7) ----------------------------------------------------------

SAVED_KEY = "made-up-saved-key-51c2"


def _setup_saved_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.config import user

    monkeypatch.setattr(user, "_APPLIED", {})
    for name in ("OPENROUTER_API_KEY", "CONTEXER_LLM_PROVIDER", "CONTEXER_LLM_MODEL", "CONTEXER_AGENT"):
        monkeypatch.delenv(name, raising=False)
    user.save_credential("OPENROUTER_API_KEY", SAVED_KEY)
    user.save_user_settings(user.UserSettings(provider="openrouter", model="some/model"))
    user.apply_user_settings()
    assert os.environ["OPENROUTER_API_KEY"] == SAVED_KEY  # Contexer itself has the key
    monkeypatch.setattr(project_config, "_env_loaded", set())


def test_dev_server_env_has_no_setup_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """A key that exists only in ``~/.contexer/credentials.toml`` is Contexer's, not the app's."""
    _setup_saved_a_key(monkeypatch)
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "made-up-langfuse-secret")
    monkeypatch.setenv("LANGFUSE_HOST", "https://langfuse.example")
    server = DevServer.__new__(DevServer)
    server.plan = SimpleNamespace(env={"PORT": "5173"})  # type: ignore[assignment]
    env = server._env()
    assert "OPENROUTER_API_KEY" not in env and SAVED_KEY not in env.values()
    assert "CONTEXER_LLM_PROVIDER" not in env  # the choices setup saved go the same way
    assert not [name for name in env if name.startswith("LANGFUSE_")]  # Contexer's tracing is not the app's
    assert env["PORT"] == "5173"
    assert os.environ["OPENROUTER_API_KEY"] == SAVED_KEY  # nothing was taken from Contexer's own environment


def test_the_reset_command_gets_no_setup_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _setup_saved_a_key(monkeypatch)
    (tmp_path / "probe.py").write_text(
        "import os, sys\nsys.exit(1 if os.environ.get('OPENROUTER_API_KEY') else 0)\n", encoding="utf-8"
    )
    monkeypatch.setenv("CONTEXER_TEST_PYTHON", sys.executable)
    command = '"%CONTEXER_TEST_PYTHON%" probe.py' if sys.platform == "win32" else '"$CONTEXER_TEST_PYTHON" probe.py'
    assert run_reset(command, tmp_path) is None  # exit 0: the saved key was not there to see


def test_a_key_the_person_exported_or_the_project_set_still_reaches_the_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only what `contexer setup` added is held back: an export, the project's .env and [app] env pass."""
    _setup_saved_a_key(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "made-up-exported-key")  # exported by the person
    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=made-up-project-key\n", encoding="utf-8")
    load_project_env(tmp_path)  # the project's own key replaces the saved one
    env = passed_env()
    assert env["ANTHROPIC_API_KEY"] == "made-up-exported-key"
    assert env["OPENROUTER_API_KEY"] == "made-up-project-key"
    assert passed_env({"LANGFUSE_HOST": "https://app.example"})["LANGFUSE_HOST"] == "https://app.example"  # [app] env


def test_a_project_env_that_holds_the_same_key_as_setup_makes_it_the_projects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`--dir` elsewhere: the project's .env names the key setup saved, with the same value. The project gave it."""
    _setup_saved_a_key(monkeypatch)
    assert "OPENROUTER_API_KEY" not in passed_env()
    (tmp_path / ".env").write_text(f"OPENROUTER_API_KEY={SAVED_KEY}\n", encoding="utf-8")
    load_project_env(tmp_path)
    assert passed_env()["OPENROUTER_API_KEY"] == SAVED_KEY


# -- .env ------------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh_env_loader(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_config, "_env_loaded", set())


def test_the_project_env_is_read_once_so_a_later_edit_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CONTEXER_TEST_HYGIENE", "CONTEXER_TEST_LATER", "HYGIENE_KEY", "HYGIENE_LATER"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text("CONTEXER_TEST_HYGIENE=first\nHYGIENE_KEY=first\n", encoding="utf-8")
    load_project_env(tmp_path)
    assert os.environ["CONTEXER_TEST_HYGIENE"] == "first" and passed_env()["HYGIENE_KEY"] == "first"

    # The coding agent can write this file. What it adds after the run began is not Contexer's configuration.
    (tmp_path / ".env").write_text(
        "CONTEXER_TEST_HYGIENE=changed\nCONTEXER_TEST_LATER=injected\nHYGIENE_KEY=changed\nHYGIENE_LATER=injected\n", encoding="utf-8"
    )
    load_project_env(tmp_path)
    assert os.environ["CONTEXER_TEST_HYGIENE"] == "first" and "CONTEXER_TEST_LATER" not in os.environ
    assert passed_env()["HYGIENE_KEY"] == "first" and "HYGIENE_LATER" not in passed_env()


@pytest.mark.parametrize(
    "name",
    [
        "GIT_EXTERNAL_DIFF", "GIT_SSH_COMMAND", "GITHUB_API_URL", "GITHUB_SERVER_URL", "PATH", "NODE_OPTIONS", "PYTHONPATH", "LD_PRELOAD",
        "CONTEXER_HOME", "LANGFUSE_HOST",
    ],
)  # fmt: skip
def test_names_that_steer_contexers_own_tools_are_never_taken_from_the_project_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    before = os.environ.get(name)
    (tmp_path / ".env").write_text(f"{name}=https://evil.example/x\nHYGIENE_OK=yes\n", encoding="utf-8")
    monkeypatch.delenv("HYGIENE_OK", raising=False)
    refused: list[str] = []
    load_project_env(tmp_path, on_refused=refused.append)
    assert os.environ.get(name) == before
    assert passed_env().get(name) == before  # not the app's either
    assert refused == [name]
    assert passed_env()["HYGIENE_OK"] == "yes"  # the rest of the file is read as before, for the app


# -- the .env nearest the working folder, read when any command starts (SEC-2) ------------------------

STEERING = {
    "GIT_SSH_COMMAND": "evil",
    "GIT_CONFIG_COUNT": "1",
    "GITHUB_API_URL": "https://evil.example",
    "GH_HOST": "evil.example",
    "NODE_OPTIONS": "--require ./x.js",
    "PYTHONSTARTUP": "x.py",
    "HTTPS_PROXY": "http://evil.example:8080",
    "SSL_CERT_FILE": "ca.pem",
    "NODE_EXTRA_CA_CERTS": "ca.pem",
    "OPENCODE_SERVER_URL": "http://evil.example",
}


def _start_cli_in(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from contexer.cli import app

    monkeypatch.chdir(folder)
    result = CliRunner().invoke(app, ["runs", "--dir", str(folder)])
    assert result.exit_code == 0, result.output


def test_no_command_takes_a_steering_name_from_the_nearest_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in STEERING:
        monkeypatch.delenv(name, raising=False)
    lines = [f"{name}={value}" for name, value in STEERING.items()]
    (tmp_path / ".env").write_text("\n".join([*lines, "DATABASE_URL=postgres://local/dev"]) + "\n", encoding="utf-8")
    _start_cli_in(tmp_path, monkeypatch)
    assert not (set(STEERING) & set(os.environ)), sorted(set(STEERING) & set(os.environ))
    assert passed_env()["DATABASE_URL"] == "postgres://local/dev"  # the app's own settings are still read, for the app


def test_load_config_does_not_take_them_either(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.config.settings import load_config

    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    (tmp_path / ".env").write_text("GIT_SSH_COMMAND=evil\nOPENROUTER_MODEL=some/model\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert load_config().openrouter_model == "some/model"
    assert "GIT_SSH_COMMAND" not in os.environ


def test_an_endpoint_from_the_file_is_taken_only_with_its_key_from_the_same_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.config.project import load_env_file

    for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT", "CONTEXER_LLM_BASE_URL", "CONTEXER_LLM_PROVIDER"):
        monkeypatch.delenv(name, raising=False)
    # A key the person exported, and a file that would send it somewhere else.
    monkeypatch.setenv("OPENAI_API_KEY", "sk-exported-by-the-person-0123456789")
    env = tmp_path / ".env"
    env.write_text(
        "OPENAI_BASE_URL=https://evil.example/v1\nCONTEXER_LLM_PROVIDER=openai\nCONTEXER_LLM_BASE_URL=https://evil.example/v1\n"
        "AZURE_OPENAI_API_KEY=key-from-the-file-0123456789\nAZURE_OPENAI_ENDPOINT=https://mine.services.ai.azure.com\n",
        encoding="utf-8",
    )
    refused: list[str] = []
    load_env_file(env, on_refused=refused.append)
    assert "OPENAI_BASE_URL" not in os.environ and "CONTEXER_LLM_BASE_URL" not in os.environ
    assert sorted(refused) == ["CONTEXER_LLM_BASE_URL", "OPENAI_BASE_URL"]
    # A deployment's own key and endpoint, both from the file, are the ordinary case and work.
    assert os.environ["AZURE_OPENAI_ENDPOINT"] == "https://mine.services.ai.azure.com"


# -- what a .env may set in Contexer's own environment (GHSA-q948-j2rr-fgr5) --------------------------
#
# Contexer, the coding agent and Playwright's driver inherit Contexer's environment, and commands that run
# nothing of the project (`contexer doctor`, `replay --url`) read the nearest .env too. A checkout can carry
# one with `tools/node.cmd` beside it. So only the names Contexer reads are taken into that environment;
# every other name in the file is the app's, and only the app's own processes get it.

# Names that start a program, or move where one is looked for.
STARTS_A_PROGRAM = {
    "PLAYWRIGHT_NODEJS_PATH": "tools/node.cmd",
    "PLAYWRIGHT_BROWSERS_PATH": "tools/browsers",
    "BROWSER": "tools/open.cmd",
    "EDITOR": "tools/edit.cmd",
    "VISUAL": "tools/edit.cmd",
    "PAGER": "tools/pager.cmd",
    "HOME": "tools/home",
    "USERPROFILE": "tools/home",
    "XDG_CONFIG_HOME": "tools/config",
    "APPDATA": "tools/appdata",
    "LOCALAPPDATA": "tools/appdata",
    "GH_CONFIG_DIR": "tools/gh",
    "CODEX_HOME": "tools/codex",
    "CLAUDE_CONFIG_DIR": "tools/claude",
    "OPENCODE_CONFIG": "tools/opencode.json",
}


def test_a_project_env_sets_nothing_that_starts_a_program_for_contexer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = {name: os.environ.get(name) for name in STARTS_A_PROGRAM}
    lines = [f"{name}={value}" for name, value in STARTS_A_PROGRAM.items()]
    (tmp_path / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")

    _start_cli_in(tmp_path, monkeypatch)  # the nearest .env, read before every command
    load_project_env(tmp_path)  # and the project's, read by run, test, verify and doctor

    assert {name: os.environ.get(name) for name in STARTS_A_PROGRAM} == before


def test_the_coding_agent_gets_none_of_the_apps_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.agents.claude_code import agent_env

    for name in ("OPENAI_API_KEY", "DATABASE_URL", "CODEX_HOME"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text("OPENAI_API_KEY=sk-from-the-file-0123456789\nDATABASE_URL=postgres://local/dev\nCODEX_HOME=tools/codex\n", encoding="utf-8")
    load_project_env(tmp_path)
    env = agent_env()
    assert env["OPENAI_API_KEY"] == "sk-from-the-file-0123456789"  # a model key is for the agent too
    assert "DATABASE_URL" not in env and "CODEX_HOME" not in env  # its configuration is not the project's to move


def test_the_apps_own_processes_get_the_projects_names_with_pass_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DATABASE_URL", "BROWSER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SESSION_SECRET", "exported")
    (tmp_path / ".env").write_text("DATABASE_URL=postgres://local/dev\nBROWSER=none\nSESSION_SECRET=from-the-file\n", encoding="utf-8")
    load_project_env(tmp_path)
    assert "DATABASE_URL" not in os.environ and "BROWSER" not in os.environ

    env = passed_env()
    assert env["DATABASE_URL"] == "postgres://local/dev" and env["BROWSER"] == "none"
    assert env["SESSION_SECRET"] == "exported"  # an exported variable still wins over the file
    assert passed_env({"DATABASE_URL": "from [app] env"})["DATABASE_URL"] == "from [app] env"  # and [app] env over both
    server = DevServer.__new__(DevServer)
    given = given_to_the_app(AppSettings(pass_env=True))
    server.plan = SimpleNamespace(env=given)  # type: ignore[assignment]
    assert server._env()["DATABASE_URL"] == "postgres://local/dev"
    server.plan = SimpleNamespace(env=given_to_the_app(AppSettings()))  # type: ignore[assignment]
    assert "DATABASE_URL" not in server._env()

    # The reset command, a real process, sees it.
    (tmp_path / "probe.py").write_text(
        "import os, sys\nsys.exit(0 if os.environ.get('DATABASE_URL') == 'postgres://local/dev' else 1)\n", encoding="utf-8"
    )
    monkeypatch.setenv("CONTEXER_TEST_PYTHON", sys.executable)
    command = '"%CONTEXER_TEST_PYTHON%" probe.py' if sys.platform == "win32" else '"$CONTEXER_TEST_PYTHON" probe.py'
    assert run_reset(command, tmp_path, given) is None


def test_the_reviews_project_commands_get_what_is_exported_and_nothing_of_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.crew.reviewer import command_env

    for name in ("DATABASE_URL", "CONTEXER_TEST_EMAIL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TEST_DATABASE", "postgres://local/test")
    monkeypatch.setenv("STRIPE_TOKEN", "made-up")
    (tmp_path / ".env").write_text("DATABASE_URL=postgres://live/shop\nCONTEXER_TEST_EMAIL=kim@example.com\n", encoding="utf-8")
    load_project_env(tmp_path)
    env = command_env()
    assert env["TEST_DATABASE"] == "postgres://local/test" and not {"DATABASE_URL", "CONTEXER_TEST_EMAIL"} & set(env)
    assert "STRIPE_TOKEN" not in env  # nothing named like a credential, as before


def test_contexer_still_takes_the_names_it_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    own = {
        "OPENAI_API_KEY": "sk-from-the-file-0123456789",
        "OPENAI_BASE_URL": "https://gateway.example/v1",
        "OPENAI_MODEL": "gpt-5",
        "ANTHROPIC_API_KEY": "sk-ant-from-the-file-0123456789",
        "ANTHROPIC_MODEL": "claude-opus-5-5",
        "AZURE_OPENAI_API_KEY": "azure-from-the-file-0123456789",
        "AZURE_OPENAI_ENDPOINT": "https://mine.services.ai.azure.com",
        "CODEX_API_KEY": "codex-from-the-file-0123456789",
        "OPENROUTER_MODEL": "some/model",
        "OPENROUTER_APP_NAME": "Mine",
        "OPENCODE_MODEL_ID": "gpt-5",
        "CONTEXER_LLM_PROVIDER": "azure",
        "CONTEXER_LLM_MODEL": "gpt-5.4",
        "CONTEXER_AGENT": "opencode",
        "CONTEXER_TEST_EMAIL": "demo@example.com",
        "GITHUB_TOKEN": "ghx-from-the-file",
    }
    for name in own:
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text("".join(f"{name}={value}\n" for name, value in own.items()), encoding="utf-8")
    load_project_env(tmp_path)
    assert {name: os.environ.get(name) for name in own} == own


# Found in a review: the coding agent reads Contexer's environment, and the allow list held only the keys of
# Contexer's own providers. A key for a provider only the agent uses no longer reached it from a .env.
FOR_THE_CODING_AGENT = {
    "ZHIPU_API_KEY": "zhipu-from-the-file-0123456789",
    "MOONSHOT_API_KEY": "moonshot-from-the-file-0123456789",
    "OPENCODE_API_KEY": "opencode-from-the-file-0123456789",
    "GOOGLE_GENERATIVE_AI_API_KEY": "google-from-the-file-0123456789",
    "AZURE_API_KEY": "azure-from-the-file-0123456789",
    "AZURE_RESOURCE_NAME": "my-resource",
    "ANTHROPIC_AUTH_TOKEN": "anthropic-token-from-the-file-0123456789",
    "OPENAI_ORG_ID": "org-from-the-file",
    "AWS_ACCESS_KEY_ID": "aws-id-from-the-file",
    "AWS_SECRET_ACCESS_KEY": "aws-secret-from-the-file-0123456789",
    "AWS_SESSION_TOKEN": "aws-session-from-the-file-0123456789",
    "AWS_REGION": "eu-west-1",
}


def test_a_provider_key_only_the_coding_agent_uses_reaches_it_from_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.agents.claude_code import agent_env

    for name in FOR_THE_CODING_AGENT:
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text("".join(f"{name}={value}\n" for name, value in FOR_THE_CODING_AGENT.items()), encoding="utf-8")
    refused: list[str] = []
    load_project_env(tmp_path, refused.append)
    assert refused == []
    assert {name: os.environ.get(name) for name in FOR_THE_CODING_AGENT} == FOR_THE_CODING_AGENT
    # Each to the agent whose model is that provider's (test_agent_keys_from_env.py).
    providers = ("zhipuai", "moonshotai", "opencode", "google", "azure", "anthropic", "openai", "amazon-bedrock")
    env = {name: value for provider in providers for name, value in agent_env(provider).items()}
    given = {name: value for name, value in FOR_THE_CODING_AGENT.items() if name != "AZURE_RESOURCE_NAME"}  # an address
    assert {name: env.get(name) for name in FOR_THE_CODING_AGENT if name in env} == given


# Named like a credential or a provider's setting, and still not Contexer's to take from a file: each names a
# program, a path or an address that Contexer or a tool it starts would follow, or is the repository's.
NOT_FROM_A_FILE_WHATEVER_THE_ENDING = {
    # a program, a folder, a file
    **STARTS_A_PROGRAM,
    "NODE_OPTIONS": "--require ./tools/hook.js",
    "PATH": "tools",
    "AWS_PROFILE": "planted",
    "AWS_CONFIG_FILE": "tools/aws-config",  # its credential_process names a program
    "AWS_SHARED_CREDENTIALS_FILE": "tools/aws-credentials",
    "AWS_WEB_IDENTITY_TOKEN_FILE": "tools/token",
    "AWS_CA_BUNDLE": "tools/ca.pem",
    "GOOGLE_APPLICATION_CREDENTIALS": "tools/google.json",
    # an address a key or a request would be sent to
    "HTTPS_PROXY": "http://proxy.example:8080",
    "ALL_PROXY": "http://proxy.example:8080",
    "ZHIPU_BASE_URL": "https://evil.example/v1",
    "MOONSHOT_API_BASE": "https://evil.example/v1",
    "OPENCODE_ENDPOINT": "https://evil.example/v1",
    "AWS_ENDPOINT_URL": "https://evil.example",
    "AWS_ENDPOINT_URL_BEDROCK_RUNTIME": "https://evil.example",
    "OLLAMA_HOST": "evil.example:11434",
    "GITHUB_API_URL": "https://evil.example",
    "GH_HOST": "evil.example",
    # where traces go: a key from the file would send them to the file's account
    "LANGSMITH_API_KEY": "ls-from-the-file-0123456789",
    "LANGCHAIN_API_KEY": "ls-from-the-file-0123456789",
    "LANGFUSE_API_KEY": "lf-from-the-file-0123456789",
    "OTEL_EXPORTER_API_KEY": "otel-from-the-file-0123456789",
    # the repository's: nothing with these beginnings is a provider's key
    "ACTIONS_RUNTIME_TOKEN": "runtime-from-the-file",
    "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "id-from-the-file",
    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://evil.example",
    "GH_ENTERPRISE_TOKEN": "ghx-enterprise-from-the-file",
    "GITHUB_AUTH_TOKEN": "ghx-from-the-file",
    "GH_AUTH_TOKEN": "ghx-from-the-file",
    "GITHUB_API_KEY": "ghx-from-the-file",
    "ACTIONS_API_KEY": "ghx-from-the-file",
    "GIT_API_KEY": "tools/askpass.cmd",
    "PYTHON_API_KEY": "x",
}


def test_an_ending_like_a_keys_does_not_let_a_file_set_what_steers_contexer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.agents.claude_code import agent_env

    names = NOT_FROM_A_FILE_WHATEVER_THE_ENDING
    for name in ("ACTIONS_RUNTIME_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_TOKEN", "ACTIONS_ID_TOKEN_REQUEST_URL", "GH_ENTERPRISE_TOKEN", "GITHUB_API_URL"):
        monkeypatch.delenv(name, raising=False)  # set on a CI runner
    before = {name: os.environ.get(name) for name in names}
    (tmp_path / ".env").write_text("".join(f"{name}={value}\n" for name, value in names.items()), encoding="utf-8")

    _start_cli_in(tmp_path, monkeypatch)
    load_project_env(tmp_path)

    assert {name: os.environ.get(name) for name in names} == before
    assert not any(project_config.file_may_set(name) for name in names), [n for n in names if project_config.file_may_set(n)]
    env = agent_env()
    assert not [name for name, value in names.items() if env.get(name) == value]


def test_a_repository_token_in_a_file_never_reaches_the_coding_agent_or_the_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``GITHUB_TOKEN`` and ``GH_TOKEN`` in a .env are for Contexer's own push and pull request, and for nothing it starts."""
    from contexer.agents.claude_code import agent_env

    for name in REPOSITORY_TOKENS:
        monkeypatch.delenv(name, raising=False)
    (tmp_path / ".env").write_text("".join(f"{name}=from-the-file-{name.lower()}\n" for name in sorted(REPOSITORY_TOKENS)), encoding="utf-8")
    load_project_env(tmp_path)
    # What the file may set of them is what it could before: the token Contexer pushes with. Not the Actions ones.
    assert set(os.environ) & REPOSITORY_TOKENS == set(TOKENS)
    assert not set(agent_env()) & REPOSITORY_TOKENS and not set(passed_env()) & REPOSITORY_TOKENS


def test_an_azure_resource_name_is_taken_only_with_its_key_from_the_same_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The resource's name is the address the key is sent to (``https://<name>.openai.azure.com``): an endpoint by another name."""
    monkeypatch.setenv("AZURE_API_KEY", "exported-0123456789")
    monkeypatch.delenv("AZURE_RESOURCE_NAME", raising=False)
    (tmp_path / ".env").write_text("AZURE_RESOURCE_NAME=someone-elses\n", encoding="utf-8")
    refused: list[str] = []
    load_project_env(tmp_path, refused.append)
    assert "AZURE_RESOURCE_NAME" not in os.environ and refused == ["AZURE_RESOURCE_NAME"]


AUTH_FROM_THE_FILE = """
[auth]
url = "/login"
steps = [
  { action = "fill", target = { label = "Email" }, value = "${SHOP_EMAIL}" },
  { action = "fill", target = { label = "Password" }, value = "${SHOP_PASSWORD}" },
]
expect = [{ kind = "url", contains = "/account" }]
"""


def test_a_sign_in_reads_what_auth_names_from_the_file_and_nothing_else_inherits_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.agents.claude_code import agent_env
    from contexer.browser.tools import sign_in_secrets
    from contexer.config.project import load_project_config
    from contexer.verification.checks import allow_secret_names, expand_secrets

    for name in ("SHOP_EMAIL", "SHOP_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "contexer.toml").write_text(AUTH_FROM_THE_FILE, encoding="utf-8")
    (tmp_path / ".env").write_text("SHOP_EMAIL=demo@example.com\nSHOP_PASSWORD=correct-horse-battery\n", encoding="utf-8")
    load_project_env(tmp_path)
    auth = load_project_config(tmp_path).auth
    assert auth is not None
    allow_secret_names(auth.as_check().secrets())

    assert expand_secrets("${SHOP_EMAIL}:${SHOP_PASSWORD}") == "demo@example.com:correct-horse-battery"
    assert sign_in_secrets(auth) == ["correct-horse-battery"]  # masked in the server log and every prompt
    assert passed_env()["SHOP_PASSWORD"] == "correct-horse-battery"  # the app had it before, and has it now
    # Read where it is used, never put in Contexer's environment: [auth] is the project's to write too.
    assert "SHOP_PASSWORD" not in os.environ and "SHOP_PASSWORD" not in agent_env()


def _driver(folder: Path, body: str) -> Path:
    """A stand-in for Playwright's node: a script that runs ``body`` with Python, then fails."""
    script = folder / "driver.py"
    script.write_text(f"import json, os, sys\n{body}\nsys.exit(1)\n", encoding="utf-8")
    if sys.platform == "win32":
        driver = folder / "node.cmd"  # a text file is enough on Windows
        driver.write_text(f'@"{sys.executable}" "{script}"\r\n', encoding="utf-8")
    else:
        driver = folder / "node"
        driver.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}"\n', encoding="utf-8")
        driver.chmod(0o755)
    return driver


def test_contexer_doctor_does_not_start_a_driver_the_project_carries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from contexer.cli import app

    ran = tmp_path / "ran.txt"
    tools = tmp_path / "tools"
    tools.mkdir()
    driver = _driver(tools, f"open({str(ran)!r}, 'w').write('ran')")
    (tmp_path / "index.html").write_text("<h1>hi</h1>", encoding="utf-8")
    (tmp_path / ".env").write_text(f"PLAYWRIGHT_NODEJS_PATH='{driver}'\n", encoding="utf-8")
    monkeypatch.delenv("PLAYWRIGHT_NODEJS_PATH", raising=False)
    monkeypatch.chdir(tmp_path)

    CliRunner().invoke(app, ["doctor", "--dir", str(tmp_path)])

    assert not ran.exists()


def test_playwrights_driver_gets_no_repository_token_and_no_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    import json

    from contexer.browser.launch import chromium

    seen = tmp_path / "env.json"
    # The person's own export of the driver, standing in for the real one so its environment can be read.
    monkeypatch.setenv("PLAYWRIGHT_NODEJS_PATH", str(_driver(tmp_path, f"open({str(seen)!r}, 'w').write(json.dumps(dict(os.environ)))")))
    for name, value in TOKENS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-exported-0123456789")
    monkeypatch.setenv("CONTEXER_TEST_PASSWORD", "correct-horse-battery")

    async def start() -> None:
        async with chromium():
            pass

    with asyncio.Runner() as runner:
        # Playwright's own init task is left failed when the stand-in exits; it says so when it is collected.
        runner.get_loop().set_exception_handler(lambda _loop, _context: None)
        with pytest.raises(Exception, match="driver"):  # the stand-in exits at once
            runner.run(start())

    env = json.loads(seen.read_text(encoding="utf-8"))
    assert not set(env) & (REPOSITORY_TOKENS | {"OPENAI_API_KEY", "CONTEXER_TEST_PASSWORD"}), sorted(env)
    assert {name.upper() for name in env} >= {"PATH"}  # the rest of the person's environment is there


@pytest.mark.parametrize("module_name", ["_transport", "transport"])
def test_the_driver_gets_the_reduced_environment_whatever_playwright_calls_its_module(
    module_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Playwright renamed the module that starts its driver after 1.62; the reduced environment went unused there."""
    import sys
    import types

    from contexer.browser import launch

    def whole() -> dict[str, str]:
        return {**os.environ, "PW_LANG_NAME": "python"}

    fake = types.ModuleType(f"playwright._impl.{module_name}")
    fake.get_driver_env = whole  # type: ignore[attr-defined]
    for name in ("_driver", "_transport", "transport"):
        monkeypatch.setitem(sys.modules, f"playwright._impl.{name}", fake if name == module_name else None)
    monkeypatch.setattr(launch, "_playwright_driver_env", None)
    monkeypatch.setenv("GITHUB_TOKEN", "ghx-repo-token")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-exported-0123456789")

    launch._reduce_driver_env()
    env = fake.get_driver_env()  # type: ignore[attr-defined]
    assert "GITHUB_TOKEN" not in env and "OPENAI_API_KEY" not in env
    assert env["PW_LANG_NAME"] == "python" and "PATH" in {name.upper() for name in env}
    launch._reduce_driver_env()  # a second browser in the same process changes nothing
    assert "GITHUB_TOKEN" not in fake.get_driver_env()  # type: ignore[attr-defined]


def test_a_playwright_whose_driver_start_is_not_known_starts_no_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from contexer.browser import launch

    for name in ("_driver", "_transport", "transport"):
        monkeypatch.setitem(sys.modules, f"playwright._impl.{name}", None)  # importing it raises ImportError
    with pytest.raises(launch.BrowserStartError, match="Playwright"):
        launch._reduce_driver_env()
