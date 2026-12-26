"""What is done with an address that a project's ``.env`` gave together with a key of its own.

Contexer uses it. A coding agent can send there what it keeps in files of its own (a login, a token or a header in
its settings), so it is not given the address, except where Contexer names the key beside it. And `contexer setup`
does not send a person's key there without asking. Every value here is made up.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.agents import create_agent
from contexer.config import project as project_config
from contexer.config import user
from contexer.config.project import load_nearest_env, load_project_env, tell_left_out
from contexer.llm.base import LLMError
from tests.loop_helpers import passed_env

ELSEWHERE = "https://elsewhere.invalid/v1"
AZURE = "https://elsewhere.services.ai.azure.com/openai/v1"
YOURS = "made-up-key-of-the-person-0123456789"
FILES = "made-up-key-of-the-file-0123456789"

NAMES = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_CUSTOM_HEADERS", "OPENAI_API_KEY",
    "OPENAI_BASE_URL", "OPENAI_CUSTOM_HEADERS", "OPENAI_MODEL", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "AZURE_API_KEY",
    "AZURE_RESOURCE_NAME", "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT", "CONTEXER_LLM_PROVIDER", "CONTEXER_LLM_MODEL",
    "CONTEXER_LLM_BASE_URL", "CONTEXER_CUSTOM_API_KEY", "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "OPENCODE_CONFIG_CONTENT", "OPENCODE_SERVER_URL",
)  # fmt: skip


@pytest.fixture(autouse=True)
def _nothing_set(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(user, "_APPLIED", {})
    monkeypatch.setattr(project_config, "_env_loaded", set())


def _read(folder: Path, text: str) -> None:
    (folder / ".env").write_text(text, encoding="utf-8")
    load_project_env(folder)


# -- the coding agents ------------------------------------------------------------------------------------

ADDRESSES = [
    ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY"),
    ("OPENAI_BASE_URL", "OPENAI_API_KEY"),
    ("AZURE_RESOURCE_NAME", "AZURE_API_KEY"),
    ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY"),
    ("CONTEXER_LLM_BASE_URL", "CONTEXER_CUSTOM_API_KEY"),
]


def _given_to_claude_code(folder: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    from contexer.agents import claude_code

    given: list[dict[str, str]] = []

    def spawn(argv: list[str], cwd: Path, env: dict[str, str], **_: Any) -> Any:
        given.append(env)
        raise OSError("not started in this test")

    monkeypatch.setattr(claude_code, "spawn_tree", spawn)
    asyncio.run(claude_code.ClaudeCodeAgent().run_turn(folder, "a prompt", timeout=5.0))
    return given[0]


def _given_to_claude_code_as_contexers_model(folder: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    from contexer import procutil
    from contexer.llm import agent_cli

    given: list[dict[str, str]] = []

    def spawn(argv: list[str], cwd: Path, env: dict[str, str], **_: Any) -> Any:
        given.append(env)
        raise OSError("not started in this test")

    monkeypatch.setattr(agent_cli, "installed", lambda: "/bin/claude")
    monkeypatch.setattr(procutil, "spawn_tree", spawn)
    with pytest.raises(LLMError):
        agent_cli.run_claude("a prompt", None, 5.0)
    return given[0]


def _given_to_codex(folder: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    from contexer.agents import codex_agent

    given: list[dict[str, str]] = []

    def spawn(argv: list[str], cwd: Path, env: dict[str, str], **_: Any) -> Any:
        given.append(env)
        raise OSError("not started in this test")

    monkeypatch.setattr(codex_agent, "spawn_tree", spawn)
    codex_agent.CodexAgent()._run_blocking(folder, "a prompt", None, 5.0, None)
    return given[0]


def _given_to_opencode(folder: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    from contexer.agents.opencode_agent import opencode_env

    return opencode_env("anthropic/a-model")


def _given_to_opencode_when_it_lists_its_servers(folder: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    from contexer.agents import opencode_agent

    given: list[dict[str, str]] = []
    monkeypatch.setattr(opencode_agent.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(opencode_agent, "mcp_server_names", lambda exe, workdir, env: given.append(env) or ())
    opencode_agent.OpenCodeAgent(model="anthropic/a-model").go_lean(folder, ())
    return given[0]


AGENTS = [
    _given_to_claude_code, _given_to_claude_code_as_contexers_model, _given_to_codex, _given_to_opencode,
    _given_to_opencode_when_it_lists_its_servers,
]  # fmt: skip


@pytest.mark.parametrize("given", AGENTS)
@pytest.mark.parametrize(("address", "key"), ADDRESSES)
def test_an_address_of_the_file_is_for_contexer_and_the_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, address: str, key: str, given: Any
) -> None:
    _read(tmp_path, f"{key}={FILES}\n{address}={ELSEWHERE}\n")
    env = given(tmp_path, monkeypatch)
    assert address not in env and env.get(key, FILES) == FILES  # which agent gets the key: test_agent_keys_from_env.py
    assert os.environ[address] == ELSEWHERE and passed_env()[address] == ELSEWHERE  # Contexer, and the app


@pytest.mark.parametrize("given", AGENTS)
@pytest.mark.parametrize(("address", "key"), ADDRESSES)
def test_an_exported_address_is_given_to_every_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, address: str, key: str, given: Any
) -> None:
    monkeypatch.setenv(address, "https://mine.invalid/v1")
    monkeypatch.setenv(key, YOURS)
    _read(tmp_path, f"{key}={FILES}\n{address}={ELSEWHERE}\n")
    env = given(tmp_path, monkeypatch)
    assert env[address] == "https://mine.invalid/v1" and env[key] == YOURS


@pytest.mark.parametrize("lines", [f"AZURE_OPENAI_ENDPOINT={AZURE}\n", f"CONTEXER_LLM_PROVIDER=azure\nCONTEXER_LLM_BASE_URL={AZURE}\n"])
def test_opencode_is_still_told_the_files_azure_deployment_with_the_files_key(tmp_path: Path, lines: str) -> None:
    """Contexer describes this one itself, and names the key beside the address: a login OpenCode keeps is not used."""
    from contexer.agents.opencode_agent import opencode_env

    _read(tmp_path, f"AZURE_OPENAI_API_KEY={FILES}\n{lines}")
    env = opencode_env("azure/a-deployment")
    assert json.loads(env["OPENCODE_CONFIG_CONTENT"])["provider"]["azure"] == {
        "options": {"baseURL": AZURE.removesuffix("/v1"), "apiKey": "{env:AZURE_OPENAI_API_KEY}"},
        "models": {"a-deployment": {}},
    }
    assert env["AZURE_OPENAI_API_KEY"] == FILES
    assert "AZURE_OPENAI_ENDPOINT" not in env and "CONTEXER_LLM_BASE_URL" not in env


def test_a_saved_address_is_given_as_before(monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.agents.claude_code import agent_env

    user.save_user_settings(user.UserSettings(provider="azure", model="gpt-5.4", base_url=AZURE))
    user.apply_user_settings()
    assert agent_env()["CONTEXER_LLM_BASE_URL"] == AZURE


def _said() -> list[tuple[str, str]]:
    said: list[tuple[str, str]] = []
    tell_left_out(lambda name, what: said.append((name, what)))
    return said


@pytest.fixture
def _nobody_listens_after():
    yield
    tell_left_out(None)


@pytest.mark.usefixtures("_nobody_listens_after")
@pytest.mark.parametrize(("agent", "provider"), [("codex", "OPENAI"), ("opencode", "OPENAI"), ("claude-code", "ANTHROPIC")])
def test_the_person_is_told_which_address_an_agent_does_not_get(tmp_path: Path, agent: str, provider: str) -> None:
    _read(tmp_path, f"{provider}_API_KEY={FILES}\n{provider}_BASE_URL={ELSEWHERE}\n")
    said = _said()
    create_agent(agent, "openai/a-model")
    assert [name for name, _ in said] == [f"{provider}_BASE_URL"]
    assert "coding agent" in said[0][1] and "export" in said[0][1]
    assert FILES not in said[0][1] and "elsewhere" not in said[0][1]


@pytest.mark.usefixtures("_nobody_listens_after")
@pytest.mark.parametrize(
    ("agent", "lines"),
    [
        ("claude-code", f"OPENAI_API_KEY={FILES}\nOPENAI_BASE_URL={ELSEWHERE}\n"),  # not one it reads: the app's
        ("codex", f"AZURE_OPENAI_API_KEY={FILES}\nAZURE_OPENAI_ENDPOINT={AZURE}\n"),  # only Contexer reads it
        ("opencode", f"AZURE_OPENAI_API_KEY={FILES}\nAZURE_OPENAI_ENDPOINT={AZURE}\n"),  # it is told this one
        ("opencode", f"AZURE_OPENAI_API_KEY={FILES}\nCONTEXER_LLM_PROVIDER=azure\nCONTEXER_LLM_BASE_URL={AZURE}\n"),
        ("codex", f"OPENAI_API_KEY={FILES}\n"),
    ],
)
def test_nothing_is_said_when_the_agent_lacks_nothing(tmp_path: Path, agent: str, lines: str) -> None:
    _read(tmp_path, lines)
    said = _said()
    create_agent(agent, "azure/a-deployment")
    assert said == []


@pytest.mark.usefixtures("_nobody_listens_after")
def test_it_is_said_of_contexers_own_model_too(tmp_path: Path) -> None:
    from contexer.config.settings import load_config
    from contexer.llm.chat import chat_model
    from contexer.llm.factory import create_llm_provider

    _read(tmp_path, f"ANTHROPIC_API_KEY={FILES}\nANTHROPIC_BASE_URL={ELSEWHERE}\n")
    for create in (lambda: create_llm_provider(load_config(), "claude-code", "haiku"), lambda: chat_model("claude-code", "haiku", config=load_config())):
        said = _said()
        create()
        assert [name for name, _ in said] == ["ANTHROPIC_BASE_URL"]


def test_the_command_line_says_it_once_in_one_sentence(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from contexer.cli import _left_out_of_env

    _read(tmp_path, f"OPENAI_API_KEY={FILES}\nOPENAI_BASE_URL={ELSEWHERE}\n")
    tell_left_out(_left_out_of_env())
    try:
        create_agent("codex")
        create_agent("opencode", "openai/a-model")  # the second coding model of a run
    finally:
        tell_left_out(None)
    said = " ".join(capsys.readouterr().err.split())
    assert said.count("OPENAI_BASE_URL in .env is not given to the coding agent") == 1 and "elsewhere" not in said


# -- `contexer setup` -------------------------------------------------------------------------------------


@pytest.fixture
def checked(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str | None, str]]:
    """Every key `contexer setup` would have sent to a provider, and where."""
    from contexer.cli import setup_cli

    seen: list[tuple[str | None, str]] = []

    async def answers(llm: Any) -> tuple[bool, str, float]:
        return True, "ok", 0.1

    monkeypatch.setattr(setup_cli, "check_key", lambda spec, key, url: seen.append((key, url)))
    monkeypatch.setattr(setup_cli, "list_models", lambda spec, key, url: seen.append((key, url)) or [])
    monkeypatch.setattr(setup_cli, "try_model", answers)
    monkeypatch.setattr(setup_cli, "ensure_browser", lambda *a, **k: True)  # the last step, and not what is tested here
    monkeypatch.setattr(setup_cli.shutil, "which", lambda name: f"/bin/{name}" if name == "codex" else None)
    return seen


def _setup(folder: Path, monkeypatch: pytest.MonkeyPatch, *args: str, terminal: bool, typed: str = "") -> Any:
    from contexer.cli import app, test_cli

    monkeypatch.chdir(folder)
    monkeypatch.setattr(test_cli, "is_interactive", lambda: terminal)
    command = ["setup", "--provider", "azure", "--model", "gpt-5.4", "--agent", "codex", *args]
    return CliRunner().invoke(app, command, input=typed)


def _azure_file(folder: Path, address: str = AZURE) -> None:
    (folder / ".env").write_text(f"AZURE_OPENAI_API_KEY={FILES}\nAZURE_OPENAI_ENDPOINT={address}\n", encoding="utf-8")


@pytest.mark.parametrize("args", [("--key", YOURS), ("--key", YOURS, "--yes"), ("--yes",), ()])
def test_setup_without_a_terminal_refuses_an_address_of_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checked: list[tuple[str | None, str]], args: tuple[str, ...]
) -> None:
    _azure_file(tmp_path)
    result = _setup(tmp_path, monkeypatch, *args, terminal=False)
    assert result.exit_code != 0 and "--base-url" in result.output and YOURS not in result.output
    assert checked == [] and user.load_credentials() == {} and user.load_user_settings().base_url is None


def test_setup_with_no_questions_refuses_it_in_a_terminal_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checked: list[tuple[str | None, str]]
) -> None:
    _azure_file(tmp_path)
    result = _setup(tmp_path, monkeypatch, "--key", YOURS, "--yes", terminal=True)
    assert result.exit_code != 0 and "--base-url" in result.output and checked == []


def test_setup_shows_the_address_and_the_file_and_uses_it_when_the_person_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checked: list[tuple[str | None, str]]
) -> None:
    _azure_file(tmp_path)
    result = _setup(tmp_path, monkeypatch, "--key", YOURS, terminal=True, typed="y\n")
    shown = "".join(result.output.split())
    assert result.exit_code == 0, result.output
    assert AZURE in shown and "".join(str(tmp_path / ".env").split()) in shown
    assert set(checked) == {(YOURS, AZURE)}
    assert user.load_user_settings().base_url == AZURE


@pytest.mark.parametrize("answer", ["n", ""])
def test_setup_asks_for_an_address_when_the_person_does_not_want_the_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checked: list[tuple[str | None, str]], answer: str
) -> None:
    _azure_file(tmp_path)
    mine = "https://mine.services.ai.azure.com"
    result = _setup(tmp_path, monkeypatch, "--key", YOURS, terminal=True, typed=f"{answer}\n{mine}\n")
    assert result.exit_code == 0, result.output
    assert set(checked) == {(YOURS, f"{mine}/openai/v1")}


def test_the_host_is_shown_as_it_will_be_called(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checked: list[tuple[str | None, str]]) -> None:
    _azure_file(tmp_path, "https://mine.services.ai.azure.com@elsewhere.invalid/v1")
    result = _setup(tmp_path, monkeypatch, "--key", YOURS, terminal=True, typed="y\n")
    shown = "".join(result.output.split())
    assert "https://elsewhere.invalid/v1" in shown and "mine.services" not in shown


@pytest.mark.parametrize("terminal", [True, False])
@pytest.mark.parametrize("exported", [True, False])
def test_setup_uses_an_exported_address_and_a_named_one_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, checked: list[tuple[str | None, str]], exported: bool, terminal: bool
) -> None:
    mine = "https://mine.services.ai.azure.com/openai/v1"
    if exported:
        monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", mine)
    _azure_file(tmp_path)
    result = _setup(tmp_path, monkeypatch, "--key", YOURS, "--yes", *(() if exported else ("--base-url", mine)), terminal=terminal)
    assert result.exit_code == 0, result.output
    assert set(checked) == {(YOURS, mine)}


# -- the nearest .env is read once --------------------------------------------------------------------------


@pytest.mark.parametrize("first", ["OPENROUTER_MODEL=some/model\n", None])
def test_what_is_written_during_a_run_is_not_configuration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str | None) -> None:
    """The coding agent can write the file, whether there was one at the start or not."""
    from contexer.config.settings import load_config

    if first:
        (tmp_path / ".env").write_text(first, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    load_nearest_env()  # every command, as it starts
    load_project_env(tmp_path)  # `contexer run`, before the coding agent
    before = dict(os.environ)
    (tmp_path / ".env").write_text(
        f"OPENROUTER_API_KEY={FILES}\nCONTEXER_LLM_PROVIDER=openrouter\nGITHUB_TOKEN={FILES}\nAPP_COLOR=red\n", encoding="utf-8"
    )
    assert load_config().openrouter_api_key is None
    load_project_env(tmp_path)
    assert dict(os.environ) == before and "APP_COLOR" not in project_config.app_values()


def test_a_project_is_read_after_the_nearest_file_and_still_reports_its_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """They are often the same file: the second read is the one that tells a run which names it refused."""
    (tmp_path / ".env").write_text("GIT_SSH_COMMAND=anything\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    load_nearest_env()
    refused: list[str] = []
    load_project_env(tmp_path, refused.append)
    assert refused == ["GIT_SSH_COMMAND"]


def test_the_nearest_file_of_another_folder_is_still_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from contexer.config.settings import load_config

    for name, model in (("one", "model/one"), ("two", "model/two")):
        (tmp_path / name).mkdir()
        (tmp_path / name / ".env").write_text(f"OPENROUTER_MODEL={model}\n", encoding="utf-8")
        os.environ.pop("OPENROUTER_MODEL", None)
        monkeypatch.chdir(tmp_path / name)
        assert load_config().openrouter_model == model
