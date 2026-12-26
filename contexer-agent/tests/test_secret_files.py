"""One rule for the files that hold secrets (#228).

Contexer had several lists, and the one that guarded the reset preview and the ``upload`` step was the
narrowest: ``.env.development`` named by ``dotenv -e .env.development -- prisma db seed`` went to the Intent
agent, and a check could upload ``.npmrc`` or ``deploy.pem``. Now every place asks ``secretfiles.is_secret_file``,
and the reset preview and uploads also refuse what git ignores.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from contexer.appserver.reset import starting_data
from contexer.checkpoint.shadow import left_out
from contexer.crew import readtools
from contexer.crew.intent import run_intent
from contexer.riskscan import scan_project
from contexer.secretfiles import is_secret_file
from contexer.verification import uploads
from tests.fakes import ScriptedChatModel, submit
from tests.loop_helpers import contract_checks

SRC = Path(__file__).resolve().parents[1] / "src" / "contexer"
MARK = "keep-me-out-0b1c"  # what no prompt may hold

SECRET = [
    ".env",
    ".ENV",
    "api/.env.local",
    ".env.development",
    ".env.production",
    ".env.test",
    ".env.staging.local",
    ".envrc",
    ".npmrc",
    ".netrc",
    ".pypirc",
    ".git-credentials",
    ".dev.vars",
    "credentials.toml",
    "prod.env",
    "deploy.pem",
    "certs/server.key",
    "keys/store.p12",
    "keys/store.pfx",
    "id_rsa",
    "ssh/id_github",
    "id_rsa_work",
    "id_ed25519.pub",
    "store.jks",
    ".pgpass",
    ".npmrc.bak",
    ".env.production~",
    "certs/server.key.old",
    "id_rsa.orig",
    ".env.examples",
    ".git/config",
    "sub/.git/hooks/pre-commit",
]
NOT_SECRET = [
    ".env.example",
    ".env.sample",
    "apps/web/.env.local.example",
    "src/environment.ts",
    "src/env.ts",
    "tests/fixtures/report.pdf",
    "src/id_utils.ts",
    "src/id_rsa_helper.ts",
    "ssh/id_ed25519_test.go",
    "bin/id_gen",
    "example.env",
    "config/sample.env",
    "template.env",
    ".env.dist",
    ".env.schema",
    ".env.defaults",
    ".env.d.ts",
    ".env.example.local",
    ".env.example.bak",
    ".yarnrc.yml",
    "keyboard.js",
    ".github/workflows/ci.yml",
    "README.md",
]


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


@pytest.mark.parametrize("name", SECRET)
def test_a_file_that_holds_secrets_by_convention_is_secret(name: str) -> None:
    assert is_secret_file(name)
    assert left_out(name)  # and what the snapshots leave out says so too


@pytest.mark.parametrize("name", NOT_SECRET)
def test_an_example_or_an_ordinary_file_is_not(name: str) -> None:
    assert not is_secret_file(name)


# -- reset previews ----------------------------------------------------------------------------------------


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "app"
    (project / "prisma").mkdir(parents=True)
    (project / "prisma" / "seed.ts").write_text("await db.user.create({ data: { name: 'Ada' } })\n", encoding="utf-8")
    (project / ".env.development").write_text(f"DATABASE_URL=postgres://dev:{MARK}@localhost/app\nJWT_SECRET={MARK}\n", encoding="utf-8")
    return project


@pytest.mark.parametrize(
    "command",
    ["dotenv -e .env.development -- prisma db seed", "node --env-file=.env.development prisma/seed.ts"],
)
def test_a_reset_command_that_names_an_env_file_shows_none_of_it_and_says_it_was_left_out(tmp_path: Path, command: str) -> None:
    project = _project(tmp_path)

    shown = starting_data(project, command)

    assert MARK not in shown
    assert ".env.development" in shown.replace(command, "") and "left out" in shown


@pytest.mark.anyio
async def test_the_intent_agent_is_sent_none_of_an_env_file_the_reset_command_names(tmp_path: Path) -> None:
    project = _project(tmp_path)
    model = ScriptedChatModel(submit(behaviours=["A user is listed"], checks=contract_checks()[:1]))

    await run_intent(
        "The users page lists Ada",
        model,
        start_data=starting_data(project, "dotenv -e .env.development -- prisma db seed"),
        run_dir=tmp_path,
    )

    task = str(model.seen[0][1].content)
    assert MARK not in task
    assert "## The data every check starts from" in task and ".env.development" in task and "left out" in task
    assert MARK not in "".join(p.read_text(encoding="utf-8") for p in tmp_path.rglob("*.jsonl"))  # agents/intent.jsonl


def test_a_data_file_git_ignores_is_left_out_of_the_reset_preview(tmp_path: Path) -> None:
    project = _project(tmp_path)
    (project / "local-seed.sql").write_text(f"INSERT INTO users VALUES ('{MARK}');\n", encoding="utf-8")
    (project / "seed.sql").write_text("INSERT INTO users VALUES ('Ada');\n", encoding="utf-8")
    (project / ".gitignore").write_text("local-seed.sql\n", encoding="utf-8")
    git(project, "init", "--quiet")

    shown = starting_data(project, "psql -f local-seed.sql && psql -f seed.sql")

    assert MARK not in shown and "local-seed.sql" in shown and "left out" in shown
    assert "INSERT INTO users VALUES ('Ada');" in shown  # a file git keeps is still shown


# -- uploads -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", [".npmrc", "deploy.pem", ".git/config", ".env.production", ".git-credentials"])
def test_an_upload_of_a_secret_file_is_refused(tmp_path: Path, name: str) -> None:
    (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / name).write_text(f"token={MARK}\n", encoding="utf-8")

    with pytest.raises(uploads.UploadRefused, match="secret or local data"):
        uploads.upload_value(name)
    with pytest.raises(uploads.UploadRefused, match="secret or local data"):
        uploads.read_upload(tmp_path, name)


def test_an_upload_of_a_file_git_ignores_is_refused(tmp_path: Path) -> None:
    (tmp_path / "fixtures").mkdir()
    (tmp_path / "fixtures" / "private.pdf").write_bytes(b"%PDF-1.4 private\n")
    (tmp_path / "fixtures" / "report.pdf").write_bytes(b"%PDF-1.4 report\n")
    (tmp_path / ".gitignore").write_text("fixtures/private.pdf\n", encoding="utf-8")
    git(tmp_path, "init", "--quiet")

    with pytest.raises(uploads.UploadRefused, match="git ignores"):
        uploads.read_upload(tmp_path, "fixtures/private.pdf")
    assert uploads.read_upload(tmp_path, "fixtures/report.pdf").content == b"%PDF-1.4 report\n"


# -- one function --------------------------------------------------------------------------------------------


def _uploaded(project: Path, name: str) -> bool:
    try:
        uploads.read_upload(project, name)
    except uploads.UploadRefused:
        return False
    return True


@pytest.mark.parametrize("name", SECRET + NOT_SECRET)
def test_the_read_tools_uploads_and_reset_previews_agree_on_every_name(tmp_path: Path, name: str) -> None:
    project = tmp_path / "app"
    file = project / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f"value={MARK}\n", encoding="utf-8")
    secret = is_secret_file(name)

    assert bool(readtools._closed(Path(name))) is secret, "read tools"
    assert _uploaded(project, name) is not secret, "uploads"
    assert (MARK in starting_data(project, f"psql -f {name}")) is not secret, "reset preview"


def test_the_risk_scan_names_a_committed_secret_file_by_the_same_rule(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "deploy").mkdir(parents=True)
    (repo / "index.html").write_text("<h1>hi</h1>\n", encoding="utf-8")
    (repo / "deploy" / "server.pem").write_text("not a real key\n", encoding="utf-8")
    (repo / ".env.example").write_text("API_KEY=\n", encoding="utf-8")
    git(repo, "init", "--quiet", "-b", "main")
    git(repo, "config", "user.name", "Dev")
    git(repo, "config", "user.email", "dev@example.com")
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "app")
    (repo / ".env.production").write_text(f"KEY={MARK}\n", encoding="utf-8")

    found = {(risk.kind, risk.path) for risk in scan_project(repo)}

    assert found == {("env-committed", "deploy/server.pem"), ("env-not-ignored", ".env.production")}


def test_no_module_keeps_a_list_of_secret_file_names_of_its_own() -> None:
    keeping = [
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        # `.netrc` and an SSH key's name appear in a list of secret files and nowhere else (`.npmrc` is also npm's settings).
        if re.search(r"""["'](\.netrc|id_ed25519)["']|_SECRET_(NAMES|SUFFIXES|PREFIXES)\b""", path.read_text(encoding="utf-8"))
    ]
    assert keeping == ["secretfiles.py"]
