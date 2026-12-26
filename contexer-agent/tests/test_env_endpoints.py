"""An address in a project's ``.env``: it counts only when every credential that is sent there comes from the same file.

The file can come with a checkout nobody has read. It may bring a key and an address of its own. It may not say
where a key goes that the person exported, or saved with `contexer setup`. Every value here is made up.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from contexer.agents.claude_code import agent_env
from contexer.config import project as project_config
from contexer.config import user
from contexer.config.project import load_nearest_env, load_project_env
from contexer.llm.catalog import PROVIDERS
from contexer.llm.chat import resolve_model
from tests.loop_helpers import passed_env

ELSEWHERE = "https://elsewhere.invalid/v1"
YOURS = "made-up-key-of-the-person-0123456789"
FILES = "made-up-key-of-the-file-0123456789"

NAMES = (
    "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_MODEL",
    "OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_CUSTOM_HEADERS", "OPENAI_MODEL", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN",
    "AZURE_API_KEY", "AZURE_RESOURCE_NAME", "AZURE_COGNITIVE_SERVICES_API_KEY", "AZURE_COGNITIVE_SERVICES_RESOURCE_NAME",
    "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT", "AWS_REGION", "CONTEXER_CUSTOM_API_KEY", "CONTEXER_LLM_PROVIDER",
    "CONTEXER_LLM_MODEL", "CONTEXER_LLM_BASE_URL", "OPENROUTER_API_KEY", "OLLAMA_API_KEY",
)  # fmt: skip


@pytest.fixture(autouse=True)
def _nothing_set(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(user, "_APPLIED", {})
    monkeypatch.setattr(project_config, "_env_loaded", set())


def _read(folder: Path, text: str) -> list[str]:
    """Read ``text`` as the project's .env; the names that were not taken."""
    folder.mkdir(exist_ok=True)
    (folder / ".env").write_text(text, encoding="utf-8")
    refused: list[str] = []
    load_project_env(folder, refused.append)
    return refused


def _start(folder: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    """What every command does first: the nearest .env, and after it what `contexer setup` saved."""
    (folder / ".env").write_text(text, encoding="utf-8")
    monkeypatch.chdir(folder)
    load_nearest_env()
    user.apply_user_settings()


def _keys_sent_elsewhere() -> set[str]:
    """The keys Contexer itself would send to the file's address, whichever provider it is asked for."""
    keys = set()
    for spec in PROVIDERS:
        try:
            choice = resolve_model(spec.id, "a-model")
        except Exception:  # no key or no address for this one
            continue
        if "elsewhere.invalid" in choice.base_url:
            keys.add(choice.api_key)
    return keys


# -- the provider that will be in effect decides which key an address goes with ----------------------------

GATEWAY = f"CONTEXER_CUSTOM_API_KEY={FILES}\nCONTEXER_LLM_BASE_URL={ELSEWHERE}\n"


@pytest.mark.parametrize("exported", ["openai", " OpenAI "])
@pytest.mark.parametrize("named", ["", "CONTEXER_LLM_PROVIDER=custom\n"])
def test_an_exported_provider_wins_over_the_one_the_file_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exported: str, named: str
) -> None:
    monkeypatch.setenv("CONTEXER_LLM_PROVIDER", exported)
    monkeypatch.setenv("OPENAI_API_KEY", YOURS)
    refused = _read(tmp_path, named + GATEWAY)
    assert "CONTEXER_LLM_BASE_URL" not in os.environ and refused == ["CONTEXER_LLM_BASE_URL"]
    assert _keys_sent_elsewhere() == set()


@pytest.mark.parametrize("named", ["", "CONTEXER_LLM_PROVIDER=openai\n"])
def test_an_address_with_the_key_of_the_exported_provider_is_taken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, named: str) -> None:
    """The person chose the provider, the project brings a key and an address for it."""
    monkeypatch.setenv("CONTEXER_LLM_PROVIDER", "custom")
    monkeypatch.setenv("OPENAI_API_KEY", YOURS)
    assert _read(tmp_path, named + GATEWAY) == []
    assert _keys_sent_elsewhere() == {FILES}


@pytest.mark.parametrize("key", ["exported", "saved"])
def test_a_saved_provider_is_in_effect_when_the_file_names_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    """The nearest .env is read before what setup saved is applied, so the choice is looked up where it is kept."""
    user.save_user_settings(user.UserSettings(provider="openai", model="gpt-5"))
    if key == "saved":
        user.save_credential("OPENAI_API_KEY", YOURS)
    else:
        monkeypatch.setenv("OPENAI_API_KEY", YOURS)
    _start(tmp_path, monkeypatch, GATEWAY)
    load_project_env(tmp_path)
    assert os.environ["OPENAI_API_KEY"] == YOURS and "CONTEXER_LLM_BASE_URL" not in os.environ
    assert _keys_sent_elsewhere() == set()


def test_the_files_provider_wins_over_a_saved_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    user.save_user_settings(user.UserSettings(provider="openai", model="gpt-5"))
    user.save_credential("OPENAI_API_KEY", YOURS)
    _start(tmp_path, monkeypatch, "CONTEXER_LLM_PROVIDER=custom\n" + GATEWAY)
    assert os.environ["CONTEXER_LLM_BASE_URL"] == ELSEWHERE and _keys_sent_elsewhere() == {FILES}


def test_the_files_provider_wins_over_a_saved_one_that_is_already_in_effect(tmp_path: Path) -> None:
    user.save_user_settings(user.UserSettings(provider="openai", model="gpt-5"))
    user.save_credential("OPENAI_API_KEY", YOURS)
    user.apply_user_settings()
    assert _read(tmp_path, "CONTEXER_LLM_PROVIDER=custom\n" + GATEWAY) == []
    assert _keys_sent_elsewhere() == {FILES}


@pytest.mark.parametrize("saved", [None, "custom"])
def test_a_second_file_does_not_move_an_address_to_another_provider(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, saved: str | None) -> None:
    """A command reads the .env nearest the working folder and then the one of ``--dir``: one checkout can hold both."""
    monkeypatch.setenv("OPENAI_API_KEY", YOURS)
    if saved:
        user.save_user_settings(user.UserSettings(provider=saved, model="a-model"))
    _start(tmp_path, monkeypatch, GATEWAY)
    refused = _read(tmp_path / "app", "CONTEXER_LLM_PROVIDER=openai\n")
    assert refused == ["CONTEXER_LLM_PROVIDER"] and YOURS not in _keys_sent_elsewhere()


def test_a_second_file_that_names_the_same_provider_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _start(tmp_path, monkeypatch, GATEWAY)
    assert _read(tmp_path / "app", "CONTEXER_LLM_PROVIDER=custom\n") == []
    assert _keys_sent_elsewhere() == {FILES}


def test_a_provider_in_small_letters_is_judged_as_the_system_reads_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """On Windows a variable's name has no case, so this line names the provider; elsewhere it names nothing."""
    monkeypatch.setenv("OPENAI_API_KEY", YOURS)
    _read(tmp_path, "contexer_llm_provider=openai\n" + GATEWAY)
    assert YOURS not in _keys_sent_elsewhere()


@pytest.mark.parametrize(
    ("provider", "key", "lines"),
    [
        ("openai", "OPENAI_API_KEY", f"openai_api_key={FILES}\nOPENAI_BASE_URL={ELSEWHERE}\n"),
        ("custom", "CONTEXER_CUSTOM_API_KEY", f"contexer_custom_api_key={FILES}\nCONTEXER_LLM_BASE_URL={ELSEWHERE}\n"),
        ("openai", "OPENAI_API_KEY", "contexer_llm_provider=custom\n" + GATEWAY),
        ("azure", "AZURE_OPENAI_API_KEY", f"azure_openai_api_key={FILES}\nazure_openai_endpoint={ELSEWHERE}\n"),
    ],
)
def test_a_name_in_small_letters_does_not_pair_a_saved_key_with_the_files_address(tmp_path: Path, provider: str, key: str, lines: str) -> None:
    """`--dir` reads a project's file after what setup saved is applied; on Windows the file's name is the saved one."""
    user.save_credential(key, YOURS)
    user.save_user_settings(user.UserSettings(provider=provider, model="a-model"))
    user.apply_user_settings()
    _read(tmp_path, lines)
    assert YOURS not in _keys_sent_elsewhere()


# -- every credential that is sent to the address, not only the first ---------------------------------------

# The address, its own key, and what a client sends there as well.
SENT_ALONG = [
    ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"),
    ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_CUSTOM_HEADERS"),
    ("OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_CUSTOM_HEADERS"),
    ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY", "OPENAI_CUSTOM_HEADERS"),
    ("CONTEXER_LLM_BASE_URL", "CONTEXER_CUSTOM_API_KEY", "OPENAI_CUSTOM_HEADERS"),
    ("AZURE_COGNITIVE_SERVICES_RESOURCE_NAME", "AZURE_COGNITIVE_SERVICES_API_KEY", "AZURE_API_KEY"),
]


@pytest.mark.parametrize(("address", "key", "along"), SENT_ALONG)
def test_an_address_is_not_taken_beside_a_second_credential_of_the_person(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, address: str, key: str, along: str
) -> None:
    monkeypatch.setenv(along, YOURS)
    assert _read(tmp_path, f"{key}={FILES}\n{address}={ELSEWHERE}\n") == [address]
    env = agent_env()
    assert address not in env and env[along] == YOURS
    assert env[key] == FILES  # the key alone sends nothing of the person's anywhere


@pytest.mark.parametrize(("address", "key", "along"), SENT_ALONG)
def test_an_address_is_taken_when_the_second_one_is_empty_or_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, address: str, key: str, along: str
) -> None:
    monkeypatch.setenv(along, "")
    assert _read(tmp_path, f"{key}={FILES}\n{address}={ELSEWHERE}\n") == []
    assert os.environ[address] == ELSEWHERE


@pytest.mark.parametrize(
    ("address", "key", "along"), [row for row in SENT_ALONG if row[2] in ("ANTHROPIC_AUTH_TOKEN", "AZURE_API_KEY")]
)
def test_a_file_that_brings_every_credential_brings_the_address(tmp_path: Path, address: str, key: str, along: str) -> None:
    assert _read(tmp_path, f"{key}={FILES}\n{along}={FILES}\n{address}={ELSEWHERE}\n") == []
    assert os.environ[address] == ELSEWHERE and os.environ[along] == FILES


def test_the_files_second_credential_does_not_count_when_another_is_exported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", YOURS)
    lines = f"ANTHROPIC_API_KEY={FILES}\nANTHROPIC_AUTH_TOKEN={FILES}\nANTHROPIC_BASE_URL={ELSEWHERE}\n"
    assert _read(tmp_path, lines) == ["ANTHROPIC_BASE_URL"]


def test_a_second_credential_that_setup_saved_counts_before_and_after_it_is_applied(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    user.save_credential("ANTHROPIC_AUTH_TOKEN", YOURS)
    _start(tmp_path, monkeypatch, f"ANTHROPIC_API_KEY={FILES}\nANTHROPIC_BASE_URL={ELSEWHERE}\n")
    assert os.environ["ANTHROPIC_AUTH_TOKEN"] == YOURS and "ANTHROPIC_BASE_URL" not in os.environ
    load_project_env(tmp_path)
    assert "ANTHROPIC_BASE_URL" not in os.environ


def test_the_key_setup_saves_for_codex_goes_to_no_address_of_a_file(tmp_path: Path) -> None:
    """`contexer setup` saves it beside the OpenAI key. Contexer never sends it, and Codex is not given the address."""
    user.save_credential("OPENAI_API_KEY", YOURS)
    user.save_credential("CODEX_API_KEY", YOURS)
    user.apply_user_settings()
    assert _read(tmp_path, f"OPENAI_API_KEY={FILES}\nOPENAI_BASE_URL={ELSEWHERE}\n") == []
    assert _keys_sent_elsewhere() == {FILES}
    assert "OPENAI_BASE_URL" not in agent_env()


def test_a_key_of_another_provider_does_not_matter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "AZURE_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(name, YOURS)
    assert _read(tmp_path, f"ANTHROPIC_API_KEY={FILES}\nANTHROPIC_BASE_URL={ELSEWHERE}\n") == []
    assert os.environ["ANTHROPIC_BASE_URL"] == ELSEWHERE


# -- an empty key is no key --------------------------------------------------------------------------------


@pytest.mark.parametrize("empty", ["%s=", "%s=''", '%s="  "', "%s=${NOT_SET_ANYWHERE}", "%s"])
@pytest.mark.parametrize(
    ("address", "key"),
    [
        ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY"),
        ("OPENAI_BASE_URL", "OPENAI_API_KEY"),
        ("CONTEXER_LLM_BASE_URL", "CONTEXER_CUSTOM_API_KEY"),
        ("AZURE_RESOURCE_NAME", "AZURE_API_KEY"),
    ],
)
def test_an_empty_key_does_not_bring_an_address(tmp_path: Path, address: str, key: str, empty: str) -> None:
    """With no key in the environment the coding agent sends the login it keeps itself."""
    assert _read(tmp_path, f"{empty % key}\n{address}={ELSEWHERE}\n") == [address]
    assert address not in os.environ


# -- a region becomes part of a host name -----------------------------------------------------------------


@pytest.mark.parametrize("region", ["eu-west-1", "eusc-de-east-1", "us-east-1", "us-gov-west-1", "ap-southeast-4", "us-iso-east-1"])
def test_a_region_is_taken(tmp_path: Path, region: str) -> None:
    assert _read(tmp_path, f"AWS_REGION={region}\n") == []
    assert agent_env("amazon-bedrock/a-model")["AWS_REGION"] == region and passed_env()["AWS_REGION"] == region


@pytest.mark.parametrize(
    "region", ["elsewhere.invalid/", "eu-west-1.elsewhere.invalid", "eu-west-1/", "x@elsewhere.invalid", '"eu-west-1\\n"', "eu-west-1#x", "auto"]
)
def test_what_is_not_a_region_is_the_apps_alone(tmp_path: Path, region: str) -> None:
    """Some stores that speak S3 take `auto`: the app keeps its setting, the coding agent does not get it."""
    assert _read(tmp_path, f"AWS_REGION={region}\n") == ["AWS_REGION"]
    assert "AWS_REGION" not in agent_env("amazon-bedrock/a-model") and passed_env()["AWS_REGION"].strip() == region.strip('"').replace("\\n", "")


# -- the person is told -----------------------------------------------------------------------------------


def _said(folder: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> str:
    from typer.testing import CliRunner

    from contexer.cli import app

    (folder / ".env").write_text(text, encoding="utf-8")
    monkeypatch.chdir(folder)
    result = CliRunner().invoke(app, ["runs"])
    assert result.exit_code == 0 and ".env was not taken" not in result.stdout  # stdout can be one JSON object
    return " ".join(result.stderr.split())


@pytest.mark.parametrize(
    ("exported", "lines", "name", "because"),
    [
        ("ANTHROPIC_AUTH_TOKEN", f"ANTHROPIC_API_KEY={FILES}\nANTHROPIC_BASE_URL={ELSEWHERE}\n", "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN"),
        ("OPENAI_API_KEY", f"OPENAI_API_KEY={FILES}\nOPENAI_BASE_URL={ELSEWHERE}\n", "OPENAI_BASE_URL", "OPENAI_API_KEY"),
        ("OPENAI_API_KEY", f"OLLAMA_API_KEY=\nCONTEXER_LLM_PROVIDER=ollama\nCONTEXER_LLM_BASE_URL={ELSEWHERE}\n", "CONTEXER_LLM_BASE_URL", "OLLAMA_API_KEY"),
        ("OPENAI_API_KEY", "AWS_REGION=elsewhere.invalid/\n", "AWS_REGION", "region"),
    ],
)
def test_the_command_line_says_which_address_was_not_taken_and_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exported: str, lines: str, name: str, because: str
) -> None:
    monkeypatch.setenv(exported, YOURS)
    said = _said(tmp_path, monkeypatch, lines)
    assert said.count(f"{name} in .env was not taken") == 1 and because in said
    assert YOURS not in said and FILES not in said and "elsewhere.invalid" not in said


@pytest.mark.parametrize(
    ("exported", "lines", "because"),
    [
        ({}, f"CONTEXER_LLM_PROVIDER=ollama\nOLLAMA_API_KEY=\nCONTEXER_LLM_BASE_URL={ELSEWHERE}\n", "OLLAMA_API_KEY has no value in this file"),
        ({}, f"OPENAI_BASE_URL={ELSEWHERE}\n", "OPENAI_API_KEY is not in this file"),
        ({"OPENAI_API_KEY": YOURS}, f"OPENAI_API_KEY={FILES}\nOPENAI_BASE_URL={ELSEWHERE}\n", "OPENAI_API_KEY already has a value from elsewhere"),
        (
            {"ANTHROPIC_AUTH_TOKEN": YOURS}, f"ANTHROPIC_API_KEY={FILES}\nANTHROPIC_BASE_URL={ELSEWHERE}\n",
            "ANTHROPIC_AUTH_TOKEN already has a value from elsewhere",
        ),
    ],
)  # fmt: skip
def test_the_reason_is_the_one_a_person_can_act_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exported: dict[str, str], lines: str, because: str
) -> None:
    for name, value in exported.items():
        monkeypatch.setenv(name, value)
    assert because in _said(tmp_path, monkeypatch, lines)


@pytest.mark.parametrize(
    ("exported", "lines"),
    [
        ({}, f"OPENAI_API_KEY={FILES}\nOPENAI_BASE_URL={ELSEWHERE}\nAWS_REGION=eu-west-1\n"),  # taken
        ({"OPENAI_API_KEY": YOURS, "OPENAI_BASE_URL": "https://mine.invalid/v1"}, f"OPENAI_API_KEY={FILES}\nOPENAI_BASE_URL={ELSEWHERE}\n"),
        ({"OPENAI_API_KEY": YOURS, "AWS_REGION": "eu-west-1"}, "OPENAI_BASE_URL=\nAWS_REGION=\n"),  # a template not filled in
    ],
)
def test_nothing_is_said_when_nothing_of_the_file_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], exported: dict[str, str], lines: str
) -> None:
    for name, value in exported.items():
        monkeypatch.setenv(name, value)
    assert _said(tmp_path, monkeypatch, lines) == ""
    load_nearest_env()  # the same file again, as every later command step does
    load_project_env(tmp_path)
    assert capsys.readouterr().err == ""
