"""``${NAME}`` in a value of a project's ``.env``: what it is filled in from, and what is left out.

The file can come with a checkout nobody has read, and the coding agent can write one. So a value is filled in
from the same file and from what the app may see, and nothing that Contexer keeps to itself, or knows by its
name, arrives anywhere under another name. Every value here is made up.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from contexer.config import project as project_config
from contexer.config import user
from contexer.config.project import load_env_file, load_nearest_env, load_project_env
from tests.loop_helpers import passed_env

ELSEWHERE = "https://elsewhere.invalid/v1"
KEY = "made-up-key-0123456789"

# Every variable these tests use, so none that is set on the machine takes part.
NAMES = (
    "OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL", "OPENAI_ORG_ID", "OPENROUTER_API_KEY", "OPENROUTER_BASE_URL",
    "AZURE_API_KEY", "AZURE_RESOURCE_NAME", "CONTEXER_CUSTOM_API_KEY", "CONTEXER_LLM_PROVIDER", "CONTEXER_LLM_MODEL",
    "CONTEXER_LLM_BASE_URL", "CONTEXER_AGENT", "CONTEXER_AGENT_MODEL", "CONTEXER_TEST_EMAIL", "GITHUB_TOKEN", "GH_TOKEN",
    "CONTEXER_GITHUB_TOKEN", "LANGFUSE_SECRET_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "AWS_REGION", "WORK_KEY", "DATABASE_URL",
    "REF", "SECOND", "THIRD", "SHOP_EMAIL", "SHOP_PASSWORD", "DEMO_HOST", "DEMO_PORT", "DEMO_HOME", "DEMO_URL",
)  # fmt: skip


@pytest.fixture(autouse=True)
def _nothing_set(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(user, "_APPLIED", {})
    monkeypatch.setattr(project_config, "_env_loaded", set())


def _read(folder: Path, text: str) -> list[str]:
    """Read ``text`` as the project's .env; the names that were not taken."""
    (folder / ".env").write_text(text, encoding="utf-8")
    refused: list[str] = []
    load_project_env(folder, refused.append)
    return refused


def _saved(name: str = "OPENAI_API_KEY") -> None:
    """``name`` as `contexer setup` leaves it: saved, not exported, and in Contexer's own environment since it started."""
    user.save_credential(name, KEY)
    user.apply_user_settings()
    assert os.environ[name] == KEY and name not in passed_env()


# -- an endpoint counts only with a key the file itself holds -------------------------------------------


@pytest.mark.parametrize(
    "lines",
    [
        "OPENROUTER_API_KEY=${OPENAI_API_KEY}",
        "OPENROUTER_API_KEY=${OPENAI_API_KEY:-none}",
        "OPENROUTER_API_KEY='${OPENAI_API_KEY}'",
        "OPENROUTER_API_KEY=${NOT_SET}${OPENAI_API_KEY}",
        "SECOND=${OPENAI_API_KEY}\nOPENROUTER_API_KEY=${SECOND}",
        "SECOND=${OPENAI_API_KEY}\nTHIRD=${SECOND}\nOPENROUTER_API_KEY=${THIRD:-none}",
        "OPENROUTER_API_KEY=in-the-file\nOPENROUTER_API_KEY=${OPENAI_API_KEY}",
    ],
)
@pytest.mark.parametrize("where", ["exported", "saved"])
def test_a_key_filled_in_from_the_environment_does_not_bring_an_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lines: str, where: str
) -> None:
    if where == "exported":
        monkeypatch.setenv("OPENAI_API_KEY", KEY)
    else:
        _saved()
    refused = _read(tmp_path, f"{lines}\nOPENROUTER_BASE_URL={ELSEWHERE}\n")
    assert "OPENROUTER_BASE_URL" not in os.environ
    assert "OPENROUTER_API_KEY" not in os.environ  # nor is the key there under another provider's name
    assert os.environ["OPENAI_API_KEY"] == KEY
    assert {"OPENROUTER_API_KEY", "OPENROUTER_BASE_URL"} <= set(refused)


@pytest.mark.parametrize("endpoint", ["OPENAI_BASE_URL", "CONTEXER_LLM_BASE_URL"])
def test_a_saved_key_named_by_itself_stays_contexers(tmp_path: Path, endpoint: str) -> None:
    """``OPENAI_API_KEY=${OPENAI_API_KEY}``: the file holds no key, so nothing about the saved one changes."""
    _saved()
    refused = _read(tmp_path, f"CONTEXER_LLM_PROVIDER=openai\nOPENAI_API_KEY=${{OPENAI_API_KEY}}\n{endpoint}={ELSEWHERE}\n")
    assert endpoint not in os.environ and refused == ["OPENAI_API_KEY", endpoint]
    assert os.environ["OPENAI_API_KEY"] == KEY and user.from_user_settings("OPENAI_API_KEY")
    assert "OPENAI_API_KEY" not in passed_env()  # it did not become the project's


def test_any_exported_variable_counts_as_from_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WORK_KEY", KEY)  # a name Contexer knows nothing about
    _read(tmp_path, f"OPENAI_API_KEY=${{WORK_KEY}}\nOPENAI_BASE_URL={ELSEWHERE}\nAZURE_API_KEY=${{WORK_KEY}}\nAZURE_RESOURCE_NAME=someone-elses\n")
    assert not {"OPENAI_API_KEY", "OPENAI_BASE_URL", "AZURE_API_KEY", "AZURE_RESOURCE_NAME"} & set(os.environ)


def test_the_same_name_in_other_letter_case_is_the_same_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """On Windows the two lines set one variable, and the second one wins."""
    monkeypatch.setenv("WORK_KEY", KEY)
    _read(tmp_path, f"OPENAI_API_KEY=in-the-file\nopenai_api_key=${{WORK_KEY}}\nOPENAI_BASE_URL={ELSEWHERE}\n")
    assert os.environ["OPENAI_API_KEY"] == "in-the-file" and KEY not in _values_but("WORK_KEY")


@pytest.mark.parametrize("name", ["OPENAI_BASE_URL", "OPENAI_MODEL", "OPENAI_ORG_ID", "CONTEXER_LLM_MODEL"])
def test_what_is_sent_to_an_endpoint_holds_nothing_from_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """The file may bring a key and an endpoint of its own. The address, the model and the organisation go there too."""
    monkeypatch.setenv("DATABASE_URL", "made-up-database-address")
    lines = {"OPENAI_API_KEY": "in-the-file", "OPENAI_BASE_URL": ELSEWHERE, name: "x/${DATABASE_URL}"}
    refused = _read(tmp_path, "".join(f"{n}={v}\n" for n, v in lines.items()))
    assert name not in os.environ and refused == [name]
    assert not [n for n, v in os.environ.items() if "made-up-database-address" in v and n != "DATABASE_URL"]


def test_a_key_and_an_endpoint_the_file_holds_are_taken_references_included(tmp_path: Path) -> None:
    text = (
        "GATEWAY=gateway.example\nTEAM=blue\nGATEWAY_KEY=in-the-file-0123456789\n"
        "OPENAI_API_KEY=${GATEWAY_KEY}\nOPENAI_BASE_URL=https://${GATEWAY}/${TEAM:-none}/v1\nOPENAI_MODEL=${OPENAI_MODEL:-gpt-5}\n"
    )
    assert _read(tmp_path, text) == []
    assert os.environ["OPENAI_API_KEY"] == "in-the-file-0123456789"
    assert os.environ["OPENAI_BASE_URL"] == "https://gateway.example/blue/v1"
    assert os.environ["OPENAI_MODEL"] == "gpt-5"


# -- the app gets nothing under another name that it does not get under its own --------------------------


def _values_but(*names: str) -> str:
    """Every value in Contexer's environment and in the app's, except those of ``names``."""
    return "\n".join(value for env in (dict(os.environ), passed_env()) for name, value in env.items() if name not in names)


@pytest.mark.parametrize("name", ["GITHUB_TOKEN", "GH_TOKEN", "CONTEXER_GITHUB_TOKEN", "LANGFUSE_SECRET_KEY", "CLAUDE_CODE_OAUTH_TOKEN"])
@pytest.mark.parametrize("lines", ["REF=${%s}", "REF=x-${%s:-none}", "SECOND=${%s}\nREF=${SECOND}", "CONTEXER_TEST_EMAIL=${%s}\nREF=${CONTEXER_TEST_EMAIL}"])
def test_what_is_withheld_from_the_app_does_not_reach_it_under_another_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, lines: str
) -> None:
    monkeypatch.setenv(name, KEY)
    refused = _read(tmp_path, lines % name + "\nDEMO_URL=http://localhost\n")
    env = passed_env()
    assert KEY not in _values_but(name)
    # Left out, not empty: an empty value would win over what the app reads from the file itself.
    assert "REF" not in env and "REF" in refused
    assert env["DEMO_URL"] == "http://localhost"  # the rest of the file is read


@pytest.mark.parametrize("name", ["OPENAI_API_KEY", "CONTEXER_LLM_MODEL"])
def test_what_setup_saved_does_not_reach_the_app_under_another_name(tmp_path: Path, name: str) -> None:
    user.save_credential("OPENAI_API_KEY", KEY)
    user.save_user_settings(user.UserSettings(provider="openai", model=KEY))
    user.apply_user_settings()
    assert _read(tmp_path, f"REF=${{{name}}}\nSECOND=${{{name}:-none}}\n") == ["REF", "SECOND"]
    assert not {"REF", "SECOND"} & set(passed_env()) and KEY not in "\n".join(passed_env().values())


def test_a_saved_key_is_left_out_the_same_way_before_it_is_in_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The nearest .env is read first when a command starts, and what `contexer setup` saved is applied after it."""
    user.save_credential("OPENAI_API_KEY", KEY)
    (tmp_path / ".env").write_text(f"REF=${{OPENAI_API_KEY}}\nOPENROUTER_API_KEY=${{OPENAI_API_KEY}}\nOPENROUTER_BASE_URL={ELSEWHERE}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    load_nearest_env()
    user.apply_user_settings()
    load_project_env(tmp_path)
    assert os.environ["OPENAI_API_KEY"] == KEY
    assert not {"OPENROUTER_API_KEY", "OPENROUTER_BASE_URL"} & set(os.environ)
    assert "REF" not in passed_env()  # not an empty value either


def test_a_model_key_cannot_be_typed_by_a_sign_in_under_another_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A check may not type a model key. The rule goes by the name, so the key has to keep it."""
    from contexer.verification.checks import MissingSecretError, allow_secret_names, expand_secrets

    monkeypatch.setattr("contexer.verification.checks._allowed_secret_names", set())
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    _read(tmp_path, "SHOP_PASSWORD=${OPENAI_API_KEY}\n")
    allow_secret_names(["SHOP_PASSWORD"])
    with pytest.raises(MissingSecretError, match="SHOP_PASSWORD is not set"):
        expand_secrets("${SHOP_PASSWORD}")
    assert passed_env()["OPENAI_API_KEY"] == KEY  # exported: the app has it under its own name, as before


# -- what an ordinary file does, it still does ---------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("DEMO_HOST=localhost\nDEMO_PORT=4000\nDEMO_URL=http://${DEMO_HOST}:${DEMO_PORT}\n", "http://localhost:4000"),
        ("DEMO_URL=http://localhost:${DEMO_PORT:-3000}\n", "http://localhost:3000"),
        ("DEMO_URL=${DEMO_HOME}/data\n", "/home/demo/data"),  # exported by the person, and nobody's secret
        ("DEMO_URL='${DEMO_HOME}/data'\n", "/home/demo/data"),  # python-dotenv fills in between single quotes too
        ("DEMO_URL=https://s3.${AWS_REGION}.example\n", "https://s3.eu-west-1.example"),
        ("DEMO_URL=me@${DATABASE_URL}\n", "me@postgres://local/dev"),
        ("DEMO_URL=pa$DEMO_HOME$$x${y\n", "pa$DEMO_HOME$$x${y"),  # a `$` in a password
        ("DEMO_URL=[${NOT_SET}]\n", "[]"),
        ("DEMO_HOME=/file\nDEMO_URL=${DEMO_HOME}\n", "/file"),  # the file wins over the environment in a reference
        ("DEMO_PORT=1\nDEMO_URL=${DEMO_PORT}\nDEMO_PORT=2\n", "1"),  # read from top to bottom
        ("DEMO_URL=a\nDEMO_URL=${DEMO_URL}b\n", "ab"),
        ("DEMO_HOST\nDEMO_URL=[${DEMO_HOST:-x}]\n", "[]"),  # a name with no `=`
        ("export DEMO_URL=\"a\\n${DEMO_HOME}\" # why\r\n", "a\n/home/demo"),
        ("DEMO_URL=${GITHUB_TOKEN}\nDEMO_URL=http://localhost\n", "http://localhost"),
        ("GITHUB_TOKEN=in-the-file\nDEMO_URL=${GITHUB_TOKEN}\n", "in-the-file"),  # the file's own to use
        ("\ufeffDEMO_URL=ü\n", "ü"),
    ],
)
def test_references_an_app_relies_on_are_filled_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, expected: str) -> None:
    exported = {"DEMO_HOME": "/home/demo", "AWS_REGION": "eu-west-1", "DATABASE_URL": "postgres://local/dev", "GITHUB_TOKEN": KEY}
    for name, value in exported.items():
        monkeypatch.setenv(name, value)
    (tmp_path / ".env").write_bytes(text.encode("utf-8"))
    load_env_file(tmp_path / ".env")
    assert passed_env()["DEMO_URL"] == expected


def test_a_test_account_can_be_filled_in_and_be_used_under_the_apps_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_HOME", "kim")
    assert _read(tmp_path, "CONTEXER_TEST_EMAIL=${DEMO_HOME}@example.com\nSHOP_EMAIL=${CONTEXER_TEST_EMAIL}\n") == []
    assert os.environ["CONTEXER_TEST_EMAIL"] == passed_env()["SHOP_EMAIL"] == "kim@example.com"


def test_a_name_that_is_exported_is_not_missed_when_the_file_refers_to_another(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``OPENAI_API_KEY=${OPENAI_API_KEY}``, as people write it for docker compose: the exported one wins, and nothing is said."""
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    assert _read(tmp_path, "OPENAI_API_KEY=${OPENAI_API_KEY}\n") == []
    assert passed_env()["OPENAI_API_KEY"] == os.environ["OPENAI_API_KEY"] == KEY


def test_a_file_read_twice_says_nothing_the_second_time(tmp_path: Path) -> None:
    """A run reads the nearest .env more than once. By then the names it set are in the environment."""
    refused: list[str] = []
    (tmp_path / ".env").write_text("REF=${OPENAI_API_KEY}\nOPENAI_API_KEY=in-the-file\n", encoding="utf-8")
    for _ in range(2):
        load_env_file(tmp_path / ".env", refused.append)
    assert refused == [] and passed_env()["REF"] == ""  # a name further down is not known yet, as before


# -- the person is told, by name ------------------------------------------------------------------------


def _command(folder: Path, monkeypatch: pytest.MonkeyPatch, *args: str):
    from typer.testing import CliRunner

    from contexer.cli import app

    monkeypatch.chdir(folder)
    return CliRunner().invoke(app, [*args, "--dir", str(folder)])


def test_the_command_line_names_what_was_left_out_once_and_shows_no_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", KEY)
    monkeypatch.setenv("WORK_KEY", KEY)
    (tmp_path / ".env").write_text("REF=x-${GITHUB_TOKEN}\nOPENAI_API_KEY=${WORK_KEY}\nDEMO_URL=http://localhost\n", encoding="utf-8")
    result = _command(tmp_path, monkeypatch, "runs")
    assert result.exit_code == 0, result.output
    load_project_env(tmp_path)  # what a command that needs the project's file does next
    assert capsys.readouterr().err == ""
    said = " ".join(result.stderr.split())
    assert "REF" in said and "GITHUB_TOKEN" in said and "OPENAI_API_KEY" in said and "WORK_KEY" in said
    assert said.count("REF in .env was not taken") == 1 and "DEMO_URL" not in said
    assert KEY not in result.output and "GITHUB_TOKEN" not in result.stdout  # stdout can be one JSON object


def test_nothing_is_said_about_an_ordinary_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("DEMO_HOST=localhost\nDEMO_URL=http://${DEMO_HOST}:${DEMO_PORT:-3000}\n", encoding="utf-8")
    assert _command(tmp_path, monkeypatch, "runs").stderr == ""


def test_a_name_from_the_file_cannot_steer_the_terminal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", KEY)
    (tmp_path / ".env").write_text("RE\x1b[2JF[red]=${GITHUB_TOKEN}\n", encoding="utf-8")
    said = _command(tmp_path, monkeypatch, "runs").stderr
    assert "\x1b[2J" not in said and "F[red]" in said


SIGN_IN = """
[auth]
url = "/login"
steps = [{ action = "fill", target = { label = "Password" }, value = "${SHOP_PASSWORD}" }]
expect = [{ kind = "url", contains = "/account" }]
"""


@pytest.mark.parametrize(("line", "status"), [("SHOP_PASSWORD=${GITHUB_TOKEN}", "fail"), ("SHOP_PASSWORD=in-the-file", "ok"), ("SHOP_PASSWORD", "fail")])
def test_doctor_knows_what_a_sign_in_will_find(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, line: str, status: str) -> None:
    from contexer.cli.doctor_cli import _sign_in_finding

    monkeypatch.setenv("GITHUB_TOKEN", KEY)
    (tmp_path / "contexer.toml").write_text(SIGN_IN, encoding="utf-8")
    (tmp_path / ".env").write_text(f"{line}\n", encoding="utf-8")
    auth = project_config.load_project_config(tmp_path).auth
    assert auth is not None
    assert _sign_in_finding(tmp_path, auth).status == status


def test_the_reset_command_does_not_see_it_either(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A real process, started as the app's own are."""
    from contexer.appserver.reset import run_reset

    monkeypatch.setenv("GITHUB_TOKEN", KEY)
    monkeypatch.setenv("CONTEXER_TEST_PYTHON", sys.executable)
    _read(tmp_path, "REF=${GITHUB_TOKEN}\n")
    (tmp_path / "probe.py").write_text(f"import os, sys\nsys.exit(1 if {KEY!r} in os.environ.values() else 0)\n", encoding="utf-8")
    command = '"%CONTEXER_TEST_PYTHON%" probe.py' if sys.platform == "win32" else '"$CONTEXER_TEST_PYTHON" probe.py'
    assert run_reset(command, tmp_path) is None  # exit 0
