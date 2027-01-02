"""The risk scan before a run (T5.1): what a coding agent's commit could leak, found before anything is spent."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from contexer.cli import app
from contexer.cli.doctor_cli import project_findings
from contexer.riskscan import scan_project
from contexer.secretfiles import named_like_a_session

KEY = "q7Rk2ZpX9vLm" + "4TnB8sWd3Yf6"  # in two halves so no scanner takes this file for a leak


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    root.mkdir()
    (root / "index.html").write_text("<h1>hi</h1>\n", encoding="utf-8")
    git(root, "init", "--quiet", "-b", "main")
    git(root, "config", "user.name", "Dev")
    git(root, "config", "user.email", "dev@example.com")
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "-m", "app")
    return root


def test_a_clean_project_has_no_risks(repo: Path) -> None:
    (repo / ".gitignore").write_text(".env\n.dev.vars\n", encoding="utf-8")
    (repo / ".env").write_text(f"API_KEY={KEY}\n", encoding="utf-8")  # ignored: where a secret belongs
    (repo / ".env.example").write_text("API_KEY=your-key-here\n", encoding="utf-8")
    assert scan_project(repo) == []


def test_an_environment_file_git_does_not_ignore_is_a_risk(repo: Path) -> None:
    (repo / ".env").write_text(f"API_KEY={KEY}\n", encoding="utf-8")
    (repo / ".dev.vars").write_text("SECRET=x\n", encoding="utf-8")
    risks = scan_project(repo)
    assert [(r.kind, r.path) for r in risks] == [("env-not-ignored", ".dev.vars"), ("env-not-ignored", ".env")]
    assert ".gitignore" in risks[0].message
    assert KEY not in " ".join(r.message for r in risks)


def test_an_environment_file_that_is_committed_says_so(repo: Path) -> None:
    (repo / ".env").write_text(f"API_KEY={KEY}\n", encoding="utf-8")
    git(repo, "add", ".env")
    git(repo, "commit", "--quiet", "-m", "oops")
    [risk] = [r for r in scan_project(repo) if r.path == ".env"]
    assert risk.kind == "env-committed" and "history" in risk.message


def test_a_secret_in_a_committed_file_is_found_and_never_repeated(repo: Path) -> None:
    (repo / "config.js").write_text(f'export const base = "/api";\nconst apiKey = "{KEY}";\n', encoding="utf-8")
    (repo / "notes.md").write_text("Use `API_KEY=your-key-here` in `.env`.\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "config")
    [risk] = scan_project(repo)
    assert (risk.kind, risk.path, risk.line) == ("secret-committed", "config.js", 2)
    assert KEY not in risk.message
    # The same line, not yet committed, is the coding agent's diff to be reviewed, not the project's history.
    (repo / "later.js").write_text(f'const token = "{KEY}";\n', encoding="utf-8")
    assert [r.path for r in scan_project(repo)] == ["config.js"]


def test_a_folder_that_is_not_a_repository_is_only_checked_for_what_needs_no_git(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("A=b\n", encoding="utf-8")
    assert scan_project(tmp_path) == []  # nothing can be committed or pushed from here


SESSIONS = [
    "auth.json", "cookies.txt", "credentials.json", "config/storageState.json", "e2e/.auth/user.json", "keys/client_secret_42.json",
    "serviceAccountKey.json", "language/cookies.txt",
]
NO_SESSIONS = [
    "locales/en/auth.json", "src/i18n/auth.json", "auth.ts", "docs/cookies.md", "auth.example.json", "signup.json", "session.json",
    "src/auth/routes.json", "app-i18n/auth.json", "_locales/auth.json", "content/de/auth.json", "content/pt-BR/auth.json",
    "e2e/.auth/package.json", "e2e/.auth/tsconfig.json", "e2e/.auth/user.schema.json", "client_secret.schema.json",
]


def test_a_committed_file_that_is_named_like_a_saved_session_is_a_risk(repo: Path) -> None:
    """#272: seen in a real repository, which commits `auth.json` and `cookies.txt`. The file is named, nothing in it is."""
    for path in [*SESSIONS, *NO_SESSIONS]:
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text("sid value-of-the-session\n", encoding="utf-8")
    assert scan_project(repo) == []  # not committed: the run's own commits are another rule's matter
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "sessions")
    assert {path for path in [*SESSIONS, *NO_SESSIONS] if named_like_a_session(path)} == set(SESSIONS)
    [risk] = scan_project(repo)
    first = sorted(SESSIONS)[:3]
    assert risk.kind == "session-committed" and risk.message.startswith(f"{', '.join(first)} and {len(SESSIONS) - 3} more are committed")
    assert "history" in risk.message and "value-of" not in risk.message


def test_files_that_are_only_named_so_leave_room_for_a_real_secret(repo: Path) -> None:
    for n in range(21):
        (repo / f"content/part{n:02}").mkdir(parents=True)
        (repo / f"content/part{n:02}/auth.json").write_text("{}\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src/config.js").write_text(f'const apiKey = "{KEY}";\n', encoding="utf-8")
    git(repo, "add", "-A")
    found, named = scan_project(repo)
    assert (found.kind, found.path) == ("secret-committed", "src/config.js")
    assert named.kind == "session-committed" and "and 18 more are committed" in named.message


def test_real_findings_up_to_the_limit_do_not_hide_them_either(repo: Path) -> None:
    for n in range(25):
        (repo / f"f{n}.js").write_text(f'const apiKey = "{KEY}";\n', encoding="utf-8")
    (repo / "zz").mkdir()
    (repo / "zz/cookies.txt").write_text("sid\n", encoding="utf-8")
    git(repo, "add", "-A")
    risks = scan_project(repo)
    assert len(risks) == 21 and risks[-1].message.startswith("zz/cookies.txt is committed")


def test_a_secret_found_in_such_a_file_is_said_once_with_its_line(repo: Path) -> None:
    (repo / "auth.json").write_text(f'{{\n"apiKey": "{KEY}"\n}}\n', encoding="utf-8")
    git(repo, "add", "-A")
    [risk] = scan_project(repo)
    assert (risk.kind, risk.line) == ("secret-committed", 2) and KEY not in risk.message


def test_doctor_warns_about_a_committed_cookies_file(repo: Path) -> None:
    (repo / "cookies.txt").write_text("sid value-of-the-session\n", encoding="utf-8")
    git(repo, "add", "-A")
    found = [f for f in project_findings(repo) if f.area == "Secrets"]
    assert [f.status for f in found] == ["warn"] and "cookies.txt" in found[0].detail and "value-of" not in found[0].detail


def test_the_scan_is_bounded(repo: Path) -> None:
    for n in range(40):
        (repo / f"f{n}.js").write_text(f'const apiKey = "{KEY}";\n', encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "-m", "many")
    assert len(scan_project(repo)) <= 20


def test_doctor_shows_the_risks(repo: Path) -> None:
    (repo / ".env").write_text("A=b\n", encoding="utf-8")
    result = CliRunner().invoke(app, ["doctor", "--dir", str(repo)])
    shown = "".join(result.output.split())  # the table folds long lines
    assert ".envisnotignoredbygit" in shown
