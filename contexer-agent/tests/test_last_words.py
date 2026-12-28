"""What an app that did not start printed last, as a terminal shows it: no secret in it, and the cause (#536).

A terminal can be the public log of a CI job. The secrets here are made up. The first half feeds a log to the view of
`contexer run`, which prints it as every command does; the second half starts real programs.
"""

from __future__ import annotations

import io
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from contexer.cli import app as cli
from contexer.cli.runview import RunView
from contexer.contract import ContractStore
from contexer.contract.models import Contract
from contexer.graph.context import RunEvent
from contexer.verification.checks import MASK

TOKEN = "fake-env-token-1234567890"
TWO_LINES = ("first-half-of-secret-AAAA", "second-half-of-secret-BBBB")
IN_TOML = "made-up-db-password-7"
ENV = f"""\
SERVICE_TOKEN={TOKEN}
SIGNING_SECRET="{TWO_LINES[0]}
{TWO_LINES[1]}"
DB_PASSWORD=sesame
ADMIN_PIN_KEY=q7
DATABASE_URL=postgres://db.test/made-up-shop
DEBUG=true
PORT=3000
HOST=http://localhost:3000
KEYCLOAK_PORT=8080
MAX_TOKENS=4096
SMTP_URL=smtp://mailer:made-up-in-an-address@mail.test
AMQP_URL=amqp://mailer:made%2Bup%2F2@mail.test
REDIS_URL=redis://:orchid@redis.test
"""
CONFIG = f"[app]\nstart = 'x'\n[app.env]\nDB_LOGIN = \"{IN_TOML}\"\n[[app.services]]\nname = \"db\"\nstart = 'y'\nport = 1\nenv = {{ SEED = \"made-up-seed-99\" }}\n"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / ".env").write_text(ENV, encoding="utf-8")
    (tmp_path / "contexer.toml").write_text(CONFIG, encoding="utf-8")
    return tmp_path


def _shown(printed: str, project: Path | None = None) -> list[str]:
    """The lines under the reason, without the heading."""
    out = io.StringIO()
    RunView(Console(file=out, width=400), project=project).handle(RunEvent("app", "The app did not start: `x` exited with code 1", log=printed))
    return [line.strip() for line in out.getvalue().splitlines() if line.strip() and "did not start" not in line and "It printed last:" not in line]


# -- no secret ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "printed, hidden",
    [
        (f"token {TOKEN}", TOKEN),
        (f"key={TOKEN}!", TOKEN),
        (f"two lines {TWO_LINES[0]}\n{TWO_LINES[1]}", TWO_LINES[1]),
        (f"two lines {TWO_LINES[0]}\\n{TWO_LINES[1]}", TWO_LINES[0]),  # as `repr` writes it
        (f"url-encoded {TOKEN.replace('-', '%2D')}", TOKEN.replace("-", "%2D")),
        (f"split {TOKEN[:9]}\u200b{TOKEN[9:]}", TOKEN[9:]),
        (f"token: {'a1' * 3000}", "a1a1"),
        ("the password is sesame", "sesame"),
        ("the pin is q7", "q7"),
        (f"from [app.env] {IN_TOML}", IN_TOML),
        ("from a service made-up-seed-99", "made-up-seed-99"),
        ("cannot reach postgres://db.test/made-up-shop", "made-up-shop"),
        ("GET https://api.test/v1?token=abcdef0123456789abcdef&x=1", "abcdef0123456789"),
        ("GET /v1?x=1&access_token=abcdef0123", "abcdef0123"),
        ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJlLWZha2U", "eyJhbGciOiJ"),
        ("authorization: 'Basic bWFkZTp1cA=='", "bWFkZTp1cA"),
        ("postgres://user:pa55word-xyz@db.test:5432/app", "pa55word-xyz"),
        ('{"clientSecret": "made-up-in-json"}', "made-up-in-json"),
        ("{ password: 'made-up-in-js' }", "made-up-in-js"),
        ("api_key: madeup123", "madeup123"),
        ("url=https://api.test/v1?token=madeup0123", "madeup0123"),  # a value beside a harmless name can hold one
        ('API_TOKEN = "made-up-with-spaces"', "made-up-with-spaces"),
        (r'"{\"token\": \"made-up-in-a-text\"}"', "made-up-in-a-text"),
        ("PGPASSWORD=made-up-in-a-line psql", "made-up-in-a-line"),
        ("AWS AKIA" + "ABCDEFGH23456789", "AKIAABCD"),
        ("slack xoxb-" + "1234567890-madeup", "1234567890-madeup"),
        ("sk-" + "madeupmadeupmadeup12345", "madeupmadeup"),
        ("No such key: sk_" + "live_madeup0madeup1", "madeup0madeup1"),
        ("No such key: sk_" + "test_madeup", "test_madeup"),
        ("No such key: rk_" + "live_madeup0madeup1", "madeup0madeup1"),
        ("bad signature for whsec_" + "madeup0madeup1", "madeup0madeup1"),
        ("jwt malformed: eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJlLWZha2U", "eyJzdWIi"),
        ('{"password"=>"made-up-in-ruby"}', "made-up-in-ruby"),
        ("{:api_token => 'made-up-in-ruby'}", "made-up-in-ruby"),
        ("535 for mailer: made-up-in-an-address", "made-up-in-an-address"),
        ("535 for mailer: made+up/2", "made+up/2"),  # %2B and %2F in the address
        ("535 for mailer: orchid", "orchid"),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIBmadeup0\nMIIBmadeup1\n-----END RSA PRIVATE KEY-----", "MIIBmadeup"),
        ("x" * 185 + f" token {TOKEN}", TOKEN[:4]),  # masked first and cut after: a cut would leave the start of it
    ],
)
def test_no_secret_reaches_the_terminal(project: Path, printed: str, hidden: str) -> None:
    said = _shown(f"it begins\n{printed}\nDatabaseError: refused", project)
    assert said[0] == "it begins" and "DatabaseError: refused" in said  # what holds no secret is there
    assert (hidden in "\n".join(said)) is False


def test_a_line_that_is_left_out_is_said_to_be(project: Path) -> None:
    said = _shown("the pin is q7\nDatabaseError: refused", project)
    assert said == ["DatabaseError: refused", "A line that may hold a secret is not shown."]


@pytest.mark.parametrize(
    "line",
    [
        "Error: listen EADDRINUSE: address already in use :::3000",
        "port 8080 is taken, and debug is true",
        "open http://localhost:3000",
        "SyntaxError: Unexpected token: end of file",
        "password=undefined, token: null",
        "Error: secretOrPrivateKey must have a value",
        "a basic example of the bearer of bad news",
        "opensesame.js:3 is not the word",
        "Error: max 4096 is more than the model has",
        "max_tokens=4096, TOKEN_TTL: 360000, maxTokens: 128000",
        "a task_live_0 and a risk_test_12 are no keys",
        "eyJ is how one begins",
    ],
)
def test_an_ordinary_value_is_not_masked(project: Path, line: str) -> None:
    assert _shown(line, project) == [line]


def test_the_files_of_the_folder_above_in_a_repository_count(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".env.local").write_text(f"SERVICE_TOKEN={TOKEN}\n", encoding="utf-8")
    app = tmp_path / "apps" / "web"
    app.mkdir(parents=True)
    assert not any(TOKEN in line for line in _shown(f"token {TOKEN}", app))


@pytest.mark.parametrize("name", [".env.test", ".env.test.local", ".env.production", ".env.production.local", ".env.staging", ".env.ci"])
@pytest.mark.parametrize("folder", ["", "apps/web"], ids=["the project", "a folder of it"])
def test_every_environment_file_of_the_project_counts(name: str, folder: str, tmp_path: Path) -> None:
    (tmp_path / folder).mkdir(parents=True, exist_ok=True)
    (tmp_path / folder / name).write_text(f"SERVICE_LOGIN={TOKEN}\n", encoding="utf-8")
    assert _shown(f"login {TOKEN}\nDatabaseError: refused", tmp_path) == [f"login {MASK}", "DatabaseError: refused"]


@pytest.mark.parametrize("name", [".env.example", ".env.sample", ".env.template", ".env.production.example"])
def test_an_example_of_one_holds_no_secret(name: str, tmp_path: Path) -> None:
    (tmp_path / name).write_text("DATABASE_URL=postgres://db.test/shop\n", encoding="utf-8")
    assert _shown("cannot reach postgres://db.test/shop", tmp_path) == ["cannot reach postgres://db.test/shop"]


@pytest.mark.parametrize("project_is_known", [True, False])
def test_a_secret_of_the_environment_contexer_runs_in_counts(project_is_known: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A CI job has its secrets there, and the app may be given them. A name that says nothing of a secret is left as it is."""
    monkeypatch.setenv("DEPLOY_TOKEN", "made-up-of-the-job")
    monkeypatch.setenv("DEPLOY_REGION", "made-up-region")
    said = _shown("made-up-of-the-job in made-up-region\nDatabaseError: refused", tmp_path if project_is_known else None)
    assert said == [f"{MASK} in made-up-region", "DatabaseError: refused"]


@pytest.mark.parametrize("project_is_known", [True, False])
def test_a_password_in_an_address_of_that_environment_counts(project_is_known: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A CI job gives the address of its database so, and the name says nothing of a secret. The app names the password alone."""
    monkeypatch.setenv("DATABASE_URL", "postgres://shop:made%2Bup-9@db.test/shop")
    monkeypatch.setenv("HOMEPAGE", "https://shop.test/about")
    said = _shown("made+up-9 is wrong\npostgres://shop:made%2Bup-9@db.test/shop\nhttps://shop.test/about", tmp_path if project_is_known else None)
    assert said[0] == f"{MASK} is wrong" and said[2] == "https://shop.test/about"
    assert said[1].endswith("@db.test/shop") and "made" not in said[1]


@pytest.mark.parametrize("name, content", [(".env", b"SERVICE_TOKEN=caf\xe9-made-up"), ("contexer.toml", b"[app\n")])
def test_nothing_is_shown_when_the_secrets_cannot_be_known(tmp_path: Path, name: str, content: bytes) -> None:
    (tmp_path / name).write_bytes(content)
    said = _shown("caf\u00e9-made-up\nDatabaseError: refused", tmp_path)
    assert said == ["What it printed is not shown: an environment file or contexer.toml cannot be read, and it may hold a secret."]


# -- the cause ------------------------------------------------------------------------------------------------

FROM_A_WORKSPACE = r"""
> dev
> npm run dev -w web


> web@1.0.0 dev
> node server.js

node:internal/modules/cjs/loader:1424
  throw err;
  ^

Error: Cannot find module 'express'
Require stack:
- C:\shop\web\server.js
    at Module._resolveFilename (node:internal/modules/cjs/loader:1421:15)
    at defaultResolveImpl (node:internal/modules/cjs/loader:1059:19)
    at Object.<anonymous> (C:\shop\web\server.js:1:1)
    at Module._compile (node:internal/modules/cjs/loader:1761:14) {
  code: 'MODULE_NOT_FOUND',
  requireStack: [
    'C:\\shop\\web\\server.js'
  ]
}

Node.js v24.12.0
npm ERR! Lifecycle script `dev` failed with error:
npm ERR! Error: command failed
npm ERR!   in workspace: web@1.0.0
npm ERR!   at location: C:\shop\web
"""
GO = "panic: DATABASE_URL is not set\n\ngoroutine 1 [running]:\n" + "".join(f"main.f{n}(...)\n\t/app/main.go:{n} +0x1d\n" for n in range(20)) + "exit status 2\n"
RUBY = "boom.rb:9:in 'connect': could not connect to DB (PG::ConnectionBad)\n" + "".join(f"\tfrom /gems/x/lib/{n}.rb:3:in 'block'\n" for n in range(24))
PHP = (
    "PHP Fatal error:  Uncaught PDOException: no driver in /app/index.php:3\nStack trace:\n"
    + "".join(f"#{n} /app/lib/{n}.php(12): connect()\n" for n in range(24))
    + "  thrown in /app/index.php on line 3\n"
)
RUST = (
    "thread 'main' panicked at src/main.rs:4:5:\nDATABASE_URL is not set\nstack backtrace:\n"
    + "".join(f"  {n:2}: shop::connect\n             at ./src/main.rs:{n}:5\n" for n in range(24))
    + "note: Some details are omitted, run with `RUST_BACKTRACE=full` for a verbose backtrace.\n"
)
JAVA = (
    'Exception in thread "main" java.lang.IllegalStateException: no database\n'
    + "".join(f"\tat shop.Main.f{n}(Main.java:{n})\n" for n in range(24))
    + "Caused by: java.net.ConnectException: refused\n\tat shop.Db.open(Db.java:3)\n\t... 24 more\n"
)


@pytest.mark.parametrize(
    "printed, said",
    [
        (GO, ["panic: DATABASE_URL is not set"]),
        (RUBY, ["boom.rb:9:in 'connect': could not connect to DB (PG::ConnectionBad)"]),
        (PHP, ["PHP Fatal error:  Uncaught PDOException: no driver in /app/index.php:3"]),
        (RUST, ["thread 'main' panicked at src/main.rs:4:5:", "DATABASE_URL is not set"]),
        (JAVA, ['Exception in thread "main" java.lang.IllegalStateException: no database', "Caused by: java.net.ConnectException: refused"]),
    ],
    ids=["go", "ruby", "php", "rust", "java"],
)
def test_the_frames_of_a_stack_are_left_out(printed: str, said: list[str]) -> None:
    assert _shown(printed) == said


def test_a_numbered_list_is_no_stack() -> None:
    said = ["Error: the settings are not complete", "1: port is missing", "2: the name of the std::shop is missing", "10: MAIL_HOST"]
    assert _shown("\n".join(["Error: the settings are not complete", *(f"  {line}" for line in said[1:])])) == said


def test_what_npm_adds_in_a_workspace_is_left_out() -> None:
    said = _shown(FROM_A_WORKSPACE)
    assert "Error: Cannot find module 'express'" in said and said[-1] == "Node.js v24.12.0"
    assert not any(line.startswith(("npm ERR!", "at ")) for line in said)


@pytest.mark.parametrize(
    "added",
    [
        "npm error Lifecycle script `dev` failed with error:\nnpm error code 1",
        " ELIFECYCLE  Command failed with exit code 1.",
        "error Command failed with exit code 1.\ninfo Visit https://yarnpkg.com/en/docs/cli/run for documentation about this command.",
        'error: script "dev" exited with code 1',
    ],
    ids=["npm", "pnpm", "yarn", "bun"],
)
def test_what_a_package_manager_adds_is_left_out(added: str) -> None:
    assert _shown(f"> dev\n> node server.js\n\nno such table: users\n{added}") == ["> dev", "> node server.js", "no such table: users"]


def test_what_a_package_manager_says_is_shown_when_nothing_else_was_said() -> None:
    assert _shown('npm error Missing script: "dev"\nnpm error') == ['npm error Missing script: "dev"', "npm error"]
    assert _shown("> dev\n> node server.js\n\nnpm error code ENOWORKSPACES")[-1] == "npm error code ENOWORKSPACES"


def test_a_cause_above_the_lines_that_are_shown_is_put_first() -> None:
    said = _shown("warming up\nError: DB is down\n" + "\n".join(f"  retry {n}" for n in range(60)))
    assert said[:3] == ["Error: DB is down", "...", "retry 42"] and said[-1] == "retry 59" and len(said) == 20


@pytest.mark.parametrize("line", ["a" * 9000, "a.b-c_" * 1500, "token" * 300, "_a" * 4500, "token=>" * 12_000], ids=["a word", "names", "token", "underscores", "arrows"])
def test_a_line_that_is_one_long_word_does_not_hold_the_command_up(line: str) -> None:
    """Node prints the line of the source an error comes from, and in minified code that is all of it."""

    def seconds(text: str) -> float:
        began = time.process_time()  # of this program and not of the clock: a computer under load stands still at times
        assert "Error: boom" in "\n".join(_shown(f"{text}\nError: boom"))
        return time.process_time() - began

    # Four times the text takes four times as long. Looked at from each of its words to its end, it takes sixteen times. Seconds
    # alone do not tell: what takes less than one here took seven on a macOS runner.
    assert seconds(line) < max(3, 8 * seconds(line[: len(line) // 4]))


def test_twenty_lines_are_shown_and_a_long_one_is_cut() -> None:
    said = _shown("\n".join(f"line {n}" for n in range(40)) + "\n" + "word " * 2000)
    assert len(said) == 20 and said[0] == "line 21" and len(said[-1]) <= 200 and said[-1].endswith("…")


# -- real programs --------------------------------------------------------------------------------------------

SAYS = f"""\
import os, sys
print("env", "{TOKEN}")
print("two lines", "{TWO_LINES[0]}\\n{TWO_LINES[1]}")
print("toml", os.environ["DB_LOGIN"])
print("GET /v1?token=abcdef0123456789abcdef")
print("cause: the database is missing")
print("$ hint: export DB=1")
sys.exit(1)
"""


@pytest.fixture
def says(project: Path) -> Path:
    (project / "server.py").write_text(SAYS, encoding="utf-8")
    (project / "contexer.toml").write_text(f"[app]\nstart = '\"{sys.executable}\" server.py {{port}}'\n[app.env]\nDB_LOGIN = \"{IN_TOML}\"\n", encoding="utf-8")
    store = ContractStore(project)
    check = {"steps": [{"action": "goto", "value": "/"}], "expect": [{"kind": "visible", "target": {"text": "hello"}}]}
    store.save(Contract.model_validate({"id": "home", "goal": "hello", "criteria": [{"id": "hello", "description": "It says hello", "check": check}]}))
    store.approve("home", by="test")
    return project


def _said(command: list[str], project: Path) -> Any:
    return CliRunner().invoke(cli, [*command, "--dir", str(project)], env={"COLUMNS": "200"})


@pytest.mark.parametrize("command", [["verify", "--all"], ["doctor", "--start"], ["replay"]], ids=["verify", "doctor", "replay"])
def test_a_command_shows_the_cause_and_no_secret(command: list[str], says: Path) -> None:
    out = re.sub(r"\x1b\[[0-9;]*m", "", _said(command, says).output)
    assert "cause: the database is missing" in out and "$ hint: export DB=1" in out  # a line of the app that begins like a command
    for name, secret in {"env": TOKEN, "first line": TWO_LINES[0], "second line": TWO_LINES[1], "toml": IN_TOML, "query": "abcdef0123456789"}.items():
        assert (secret in out) is False, name


def test_the_log_is_masked_in_json_mode_on_the_terminal_too(says: Path) -> None:
    result = _said(["verify", "--all", "--json"], says)
    assert "cause: the database is missing" in result.stderr and (TOKEN in result.stderr) is False
    assert json.loads(result.stdout)["server_log_tail"].startswith("$ ")  # as it was
