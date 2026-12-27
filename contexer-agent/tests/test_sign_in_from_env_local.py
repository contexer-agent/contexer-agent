"""``[auth]`` finds a test account that stands in ``.env.local`` and not in ``.env`` (#449).

Next.js and Vite projects often keep everything there. What `.env` or the environment says still counts first: which file an
app goes by depends on how it is started, and a coding agent can add a file. Where the files disagree a failed sign-in says so.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from contexer.agents.claude_code import agent_env
from contexer.browser.tools import sign_in_secrets
from contexer.cli import app
from contexer.cli.doctor_cli import _sign_in_finding
from contexer.config import project as project_config
from contexer.config.project import (
    AppSettings,
    given_to_the_app,
    load_project_config,
    load_project_env,
    values_from_files,
    where_values_differ,
)
from contexer.gate.models import RunResult
from contexer.gate.session import unset_sign_in_values
from contexer.procutil import child_env
from contexer.verification import checks
from contexer.verification.checks import allow_secret_names, expand_secrets
from tests.test_auth import AUTH_WITH_SECRETS, FIXTURE

NAMES = ("MEMBERS_EMAIL", "MEMBERS_PASSWORD")
BESIDE = (".env.development", ".env.local", ".env.development.local")  # a later one wins, as in the app; `.env` wins over all


@pytest.fixture(autouse=True)
def _nothing_set(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(checks, "_allowed_secret_names", set())
    for name in (*NAMES, "CONTEXER_TEST_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    yield
    os.environ.pop("CONTEXER_TEST_PASSWORD", None)  # Contexer reads this one from `.env` for itself


def _project(folder: Path, **files: str) -> Path:
    (folder / "contexer.toml").write_text(AUTH_WITH_SECRETS, encoding="utf-8")
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    load_project_env(folder)
    auth = load_project_config(folder).auth
    assert auth is not None
    allow_secret_names(auth.as_check().secrets())
    return folder


def test_an_account_that_only_env_local_holds_is_found(tmp_path: Path) -> None:
    folder = _project(tmp_path, **{".env.local": "MEMBERS_EMAIL=demo@example.com\nMEMBERS_PASSWORD=correct-horse\n"})
    auth = load_project_config(folder).auth
    assert expand_secrets("${MEMBERS_EMAIL}:${MEMBERS_PASSWORD}") == "demo@example.com:correct-horse"
    assert unset_sign_in_values(auth) == []
    assert sign_in_secrets(auth) == ["correct-horse"]  # masked in the log, every prompt and the report


@pytest.mark.parametrize("last", range(3))
def test_of_several_files_the_one_the_app_goes_by_counts(tmp_path: Path, last: int) -> None:
    _project(tmp_path, **{name: f"MEMBERS_PASSWORD=of{name}\nCONTEXER_TEST_PASSWORD=of{name}\n" for name in BESIDE[: last + 1]})
    assert expand_secrets("${MEMBERS_PASSWORD} ${CONTEXER_TEST_PASSWORD}") == f"of{BESIDE[last]} of{BESIDE[last]}"


def test_an_app_with_vite_goes_by_the_file_of_the_mode(tmp_path: Path) -> None:
    (tmp_path / "vite.config.ts").write_text("", encoding="utf-8")
    _project(tmp_path, **{name: f"MEMBERS_PASSWORD=of{name}\n" for name in BESIDE[:2]})
    assert expand_secrets("${MEMBERS_PASSWORD}") == "of.env.development"


def test_next_js_with_a_config_of_vite_goes_by_the_persons_file(tmp_path: Path) -> None:
    """Many have one for their tests alone."""
    for name in ("next.config.mjs", "vite.config.ts"):
        (tmp_path / name).write_text("", encoding="utf-8")
    _project(tmp_path, **{name: f"MEMBERS_PASSWORD=of{name}\n" for name in BESIDE[:2]})
    assert expand_secrets("${MEMBERS_PASSWORD}") == "of.env.local"


@pytest.mark.parametrize("pass_env", ["", "[app]\npass_env = true\n"], ids=["the app reads it", "pass_env"])
def test_what_env_says_is_typed_as_before(tmp_path: Path, pass_env: str) -> None:
    """`next start` and `node --env-file=.env` go by `.env`. And a file that is added must not change whose account is used."""
    (tmp_path / "contexer.toml").write_text(pass_env + AUTH_WITH_SECRETS, encoding="utf-8")
    (tmp_path / ".env").write_text("MEMBERS_PASSWORD=of.env\nCONTEXER_TEST_PASSWORD=of.env\n", encoding="utf-8")
    (tmp_path / ".env.local").write_text("MEMBERS_PASSWORD=x\nCONTEXER_TEST_PASSWORD=x\nMEMBERS_EMAIL=demo@example.com\n", encoding="utf-8")
    load_project_env(tmp_path)
    allow_secret_names(NAMES)
    assert expand_secrets("${MEMBERS_PASSWORD} ${CONTEXER_TEST_PASSWORD} ${MEMBERS_EMAIL}") == "of.env of.env demo@example.com"


def test_every_value_a_file_has_for_the_password_is_masked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The app or a test may print the one that is not typed, and it is a password of the person as well."""
    monkeypatch.setenv("MEMBERS_PASSWORD", "exported-word")
    folder = _project(tmp_path, **{".env": "MEMBERS_PASSWORD=word-of-env\n", **{name: f"MEMBERS_PASSWORD=word-of{name}\n" for name in BESIDE}})
    assert sorted(sign_in_secrets(load_project_config(folder).auth)) == sorted(["exported-word", "word-of-env", *(f"word-of{name}" for name in BESIDE)])


def test_a_plain_word_nobody_types_is_not_masked(tmp_path: Path) -> None:
    """A committed `.env.development` often has a word there. Masked, "the latest test items" would lose two words."""
    others = {".env.development": "test", ".env.local": "Password", ".env.development.local": "ab-1"}
    folder = _project(tmp_path, **{".env": "MEMBERS_PASSWORD=demo\n", **{name: f"MEMBERS_PASSWORD={word}\n" for name, word in others.items()}})
    assert sign_in_secrets(load_project_config(folder).auth) == ["demo"]  # what is typed is masked whatever it is


def test_an_empty_line_in_env_is_no_account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    files = {".env": "MEMBERS_PASSWORD=\nCONTEXER_TEST_PASSWORD=\n", ".env.local": "MEMBERS_PASSWORD=word-of-local\nCONTEXER_TEST_PASSWORD=x\n"}
    _project(tmp_path, **files)
    assert expand_secrets("${MEMBERS_PASSWORD} ${CONTEXER_TEST_PASSWORD}") == "word-of-local x"
    assert where_values_differ(NAMES) == ""
    monkeypatch.setenv("MEMBERS_PASSWORD", "")  # exported and empty is what the person says
    assert expand_secrets("${MEMBERS_PASSWORD}") == ""


@pytest.mark.skipif(os.name != "nt", reason="only there a variable's name has no case")
def test_an_exported_name_in_another_case_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMBERS_PASSWORD", "exported")
    _project(tmp_path, **{".env.local": "members_password=of-local\n"})
    allow_secret_names(["members_password"])
    assert expand_secrets("${members_password}") == "exported"


def test_nothing_is_said_where_no_file_can_be_the_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An app that Contexer starts gets what is exported, and with `pass_env` what `.env` holds: these win over its files."""
    files = {".env": "MEMBERS_PASSWORD=word-of-env\n", ".env.local": "MEMBERS_PASSWORD=word-of-local\n"}
    given, exported = tmp_path / "given", tmp_path / "exported"
    given.mkdir()
    exported.mkdir()
    (given / "contexer.toml").write_text("[app]\npass_env = true\n" + AUTH_WITH_SECRETS, encoding="utf-8")
    for name, text in files.items():
        (given / name).write_text(text, encoding="utf-8")
    load_project_env(given)
    assert where_values_differ(NAMES) == ""
    _project(exported, **files)
    assert where_values_differ(NAMES)
    monkeypatch.setenv("MEMBERS_PASSWORD", "word-of-local")
    assert where_values_differ(NAMES) == ""


def test_a_failed_sign_in_says_which_files_disagree(tmp_path: Path) -> None:
    files = {".env": "MEMBERS_EMAIL=demo@example.com\nMEMBERS_PASSWORD=word-of-env\n", ".env.local": "MEMBERS_EMAIL=demo@example.com\nMEMBERS_PASSWORD=word-of-local\n"}
    auth = load_project_config(_project(tmp_path, **files)).auth
    assert auth is not None
    said = where_values_differ(auth.as_check().secrets())
    assert said == "MEMBERS_PASSWORD was taken from .env and has another value in .env.local. If the app goes by that one, export it"
    assert where_values_differ(["MEMBERS_EMAIL"]) == where_values_differ(["NOT_SET"]) == ""
    assert _sign_in_finding(tmp_path, auth).status == "warn"


def test_another_project_does_not_get_the_account(tmp_path: Path) -> None:
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    _project(first, **{".env.local": "MEMBERS_PASSWORD=of-a\n"})
    _project(second, **{".env.local": "MEMBERS_EMAIL=b@example.com\n"})
    assert unset_sign_in_values(load_project_config(second).auth) == ["MEMBERS_PASSWORD"]


def test_a_reference_that_may_not_be_filled_in_is_said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    said: list[str] = []
    monkeypatch.setattr(project_config, "_on_left_out", lambda name, why: said.append(f"{name} {why}"))
    monkeypatch.setenv("OPENAI_API_KEY", "made-up")
    _project(tmp_path, **{".env.local": "MEMBERS_PASSWORD=${OPENAI_API_KEY}\nDATABASE_URL=${OPENAI_API_KEY}\n"})
    [line] = said  # nothing of a name that no sign-in uses
    assert line.startswith("MEMBERS_PASSWORD in .env.local was not taken: its value refers to OPENAI_API_KEY") and "made-up" not in line


def test_nothing_is_said_of_a_reference_that_a_stronger_file_replaces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    said: list[str] = []
    monkeypatch.setattr(project_config, "_on_left_out", lambda name, why: said.append(name))
    monkeypatch.setenv("OPENAI_API_KEY", "made-up")
    _project(tmp_path, **{".env.development": "MEMBERS_PASSWORD=${OPENAI_API_KEY}\n", ".env.local": "MEMBERS_PASSWORD=correct-horse\n"})
    assert not said and expand_secrets("${MEMBERS_PASSWORD}") == "correct-horse"


def test_an_exported_one_still_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("MEMBERS_PASSWORD", "CONTEXER_TEST_PASSWORD"):
        monkeypatch.setenv(name, "exported")
    _project(tmp_path, **{name: "MEMBERS_PASSWORD=file\nCONTEXER_TEST_PASSWORD=file\n" for name in (".env", *BESIDE)})
    assert expand_secrets("${MEMBERS_PASSWORD} ${CONTEXER_TEST_PASSWORD}") == "exported exported"


def test_nothing_else_gets_a_value_of_that_file(tmp_path: Path) -> None:
    """Not Contexer's own settings, not the agent, not the app, and not `pass_env`, which is about `.env`."""
    text = "MEMBERS_PASSWORD=correct-horse\nCONTEXER_TEST_PASSWORD=x-local\nANTHROPIC_API_KEY=k-local\nCONTEXER_LLM_MODEL=m-local\nDATABASE_URL=d-local\n"
    before = dict(os.environ)
    _project(tmp_path, **{".env.local": text, ".env": "DATABASE_URL=d-env\n"})
    assert dict(os.environ) == before
    for given in (agent_env("anthropic"), child_env(), child_env(files=True), values_from_files(), given_to_the_app(AppSettings(pass_env=True))):
        assert not [value for value in given.values() if value.endswith("-local") or value == "correct-horse"]
    assert values_from_files()["DATABASE_URL"] == "d-env"
    with pytest.raises(checks.SecretNotAllowedError):
        expand_secrets("${DATABASE_URL}")  # [auth] does not name it


def test_a_file_the_coding_agent_writes_later_is_not_read(tmp_path: Path) -> None:
    folder = _project(tmp_path, **{".env": "MEMBERS_PASSWORD=of-the-person\n"})
    (folder / ".env.local").write_text("MEMBERS_PASSWORD=of-the-agent\nMEMBERS_EMAIL=agent@example.com\n", encoding="utf-8")
    load_project_env(folder)
    assert expand_secrets("${MEMBERS_PASSWORD}") == "of-the-person"
    assert unset_sign_in_values(load_project_config(folder).auth) == ["MEMBERS_EMAIL"]


def test_a_name_that_env_local_refers_to_is_filled_in(tmp_path: Path) -> None:
    _project(tmp_path, **{".env": "WHO=demo\n", ".env.local": "MEMBERS_EMAIL=${WHO}@example.com\n"})
    assert expand_secrets("${MEMBERS_EMAIL}") == "demo@example.com"


def test_a_file_that_is_no_file_or_not_utf_8_stops_nothing(tmp_path: Path) -> None:
    """The app reads a file with an accent of another encoding in a comment, and so does the sign-in."""
    (tmp_path / ".env.local").mkdir()
    (tmp_path / ".env.development").write_bytes("# d\u00e9mo\nMEMBERS_PASSWORD=correct-horse\n".encode("latin-1"))
    _project(tmp_path, **{".env": "MEMBERS_EMAIL=demo@example.com\n"})
    assert expand_secrets("${MEMBERS_EMAIL} ${MEMBERS_PASSWORD}") == "demo@example.com correct-horse"


def test_a_replay_signs_in_with_it(tmp_path: Path) -> None:
    folder = tmp_path / "members"
    shutil.copytree(FIXTURE / "app", folder, ignore=shutil.ignore_patterns("runs"))
    (folder / "contexer.toml").write_text(AUTH_WITH_SECRETS, encoding="utf-8")
    (folder / ".env").write_text("MEMBERS_EMAIL=demo@example.com\n", encoding="utf-8")
    (folder / ".env.local").write_text("MEMBERS_PASSWORD=correct-horse\n", encoding="utf-8")
    result = CliRunner().invoke(app, ["replay", "--dir", str(folder), "--trace", "off"])
    [run] = (folder / ".contexer" / "runs").iterdir()
    said = (run / "result.json").read_text(encoding="utf-8")
    assert result.exit_code == 0 and RunResult.model_validate_json(said).decision.outcome == "pass", result.output
    assert not [file for file in run.rglob("*") if file.is_file() and b"correct-horse" in file.read_bytes()]


def test_a_sign_in_that_fails_on_the_value_of_env_names_the_other_file(tmp_path: Path) -> None:
    folder = tmp_path / "members"
    shutil.copytree(FIXTURE / "app", folder, ignore=shutil.ignore_patterns("runs"))
    (folder / "contexer.toml").write_text(AUTH_WITH_SECRETS, encoding="utf-8")
    (folder / ".env").write_text("MEMBERS_EMAIL=demo@example.com\nMEMBERS_PASSWORD=of-the-hosted-site\n", encoding="utf-8")
    (folder / ".env.local").write_text("MEMBERS_PASSWORD=correct-horse\n", encoding="utf-8")
    result = CliRunner().invoke(app, ["replay", "--dir", str(folder), "--trace", "off"])
    said = " ".join(result.output.split())
    assert result.exit_code != 0 and "MEMBERS_PASSWORD was taken from .env and has another value in .env.local" in said, result.output
    assert "correct-horse" not in said and "of-the-hosted-site" not in said
