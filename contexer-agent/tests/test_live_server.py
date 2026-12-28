"""An app that would use its hosted, live server says so before a check works on it (#406).

The front end reads the address of its server from a variable, and its code falls back to the hosted one when that is
not set. The calls are made by the app's own server, so nothing in the browser shows it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

from contexer.appserver.app import AppStartError
from contexer.appserver.liveserver import live_servers, said_in_a_report
from contexer.cli import app, gate_cli, issue_cli, run_cli, test_cli
from contexer.config import project as project_config
from contexer.config.project import (
    AppSettings,
    ProjectConfigError,
    ServiceSettings,
    load_project_config,
    load_project_env,
)
from contexer.contract import ContractStore
from contexer.controller import RunSettings
from contexer.graph import GraphController
from contexer.integrations import replay as replaying
from contexer.integrations import stop_hook
from tests.fakes import ScriptedChatModel
from tests.loop_helpers import GOOD_JS, RecordingAgent, contract, copy_todo, fast_runner
from tests.test_issue_flow import _post_draft, git, github

__all__ = ["github"]  # a repository with an issue, and the API it is on

LIVE = "https://acme-worker.acme.workers.dev"
HOST = "acme-worker.acme.workers.dev"
SECRET = "hunter2-word"


@pytest.fixture(autouse=True)
def _nothing_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_config, "_APP_VALUES", {})
    for name in ("API_URL", "API_BASE", "WORKER_API_BASE_URL", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)


def _project(folder: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    return folder


def _said(folder: Path, settings: AppSettings | None = None) -> list[str]:
    load_project_env(folder)
    return [server.line() for server in live_servers(folder, settings or AppSettings())]


# -- in the code ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("file", "code"),
    [
        ("lib/api.ts", f'const API =\n  process.env.API_URL || "{LIVE}"\n'),
        ("lib/api.ts", f"const API = process.env.API_URL ?? '{LIVE}/v1';"),
        ("lib/api.ts", f"const API = (process.env['API_URL'] as string)?.trim() || `{LIVE}`"),
        ("lib/api.ts", f'const API = process.env.API_URL ? process.env.API_URL : "{LIVE}"'),
        ("src/api.js", f'export const api = import.meta.env.API_URL || "{LIVE}"'),
        ("src/env.ts", f'const {{ PORT = "3000", API_URL = "{LIVE}" }} = process.env'),
        ("src/env.ts", f'export const env = createEnv({{ API_URL: z.string().url().default("{LIVE}") }})'),
        ("app/page.vue", f'<script>const api = process.env.API_URL || "{LIVE}"</script>'),
        ("settings.py", f'API = os.environ.get("API_URL", "{LIVE}")'),
        ("settings.py", f'API = os.getenv("API_URL") or "{LIVE}"'),
        ("settings.py", f'API = env("API_URL", default="{LIVE}")'),
        ("config/app.rb", f'api = ENV.fetch("API_URL", "{LIVE}")'),
        ("config/app.php", f"'api' => env('API_URL', '{LIVE}'),"),
    ],
)
def test_a_hosted_address_that_stands_in_for_a_variable_is_named(tmp_path: Path, file: str, code: str) -> None:
    said = _said(_project(tmp_path, {file: "\n" + code}))
    assert len(said) == 1 and "API_URL is not set" in said[0] and HOST in said[0] and f"{file}:" in said[0], said


def test_two_variables_are_one_line_and_either_of_them_settles_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _project(tmp_path, {"api.ts": f'const a = process.env.API_URL || process.env.API_BASE || "{LIVE}"'})
    assert "API_URL and API_BASE are not set" in _said(folder)[0] and len(_said(folder)) == 1
    monkeypatch.setenv("API_BASE", "http://localhost:8787")
    assert _said(folder) == []


@pytest.mark.parametrize(
    "code",
    [
        f'// const API = process.env.API_URL || "{LIVE}"',
        f'const links = {{ api: process.env.API_URL, home: "{LIVE}" }}',
        f'use(process.env.API_URL, "{LIVE}")',
        'const API = process.env.API_URL || "http://localhost:8787"',
        'const API = process.env.API_URL || "http://api:8000"',  # a Compose service
        'const API = process.env.API_URL || "http://192.168.1.4:8000"',
        'const API = process.env.API_URL || "https://api.example.com"',  # goes nowhere
        'const API = process.env.API_URL || "https://your-project.supabase.co"',
        'const API = process.env.API_URL || `https://${process.env.HOST}/v1`',  # which host is not known
        f'const font = process.env.FONT_URL || "{LIVE}/inter.woff2"',
        f'const docs = process.env.NEXT_PUBLIC_DOCS_URL || "{LIVE}"',
        f'const site = process.env.NEXT_PUBLIC_SITE_URL || "{LIVE}"',  # its own public address, for links
        'const base = process.env.OPENAI_BASE_URL || "https://api.openai.com/v1"',  # the same address for everybody
        'const base = process.env.GITHUB_API || "https://api.github.com"',
        'const API = process.env.API_URL || "https://..."',
        f'const API = "{LIVE}"',  # no variable: the app has only this one, and says so itself
    ],
)
def test_what_is_no_server_of_the_app_gives_no_message(tmp_path: Path, code: str) -> None:
    assert _said(_project(tmp_path, {"src/api.ts": code})) == []


@pytest.mark.parametrize(
    ("file", "comment"),
    [
        ("api.py", f"# API = os.getenv('API_URL', '{LIVE}')"),
        ("api.py", f"    # API = os.environ.get('API_URL') or '{LIVE}'"),
        ("src/api.ts", f'/** Set it.\n * process.env.API_URL || "{LIVE}"\n */'),
        ("src/api.ts", f'/* process.env.API_URL || "{LIVE}" */'),
        ("src/Api.vue", f'<!-- process.env.API_URL || "{LIVE}" -->'),
    ],
)
def test_a_comment_is_no_code(tmp_path: Path, file: str, comment: str) -> None:
    assert _said(_project(tmp_path, {file: comment})) == []


@pytest.mark.parametrize("file", ["tests/api.ts", "src/api.test.ts", "e2e/api.ts", "docs/api.js", "src/api.stories.tsx", "types/env.d.ts", "README.md"])
def test_code_that_the_app_does_not_run_is_not_read(tmp_path: Path, file: str) -> None:
    assert _said(_project(tmp_path, {file: f'const API = process.env.API_URL || "{LIVE}"'})) == []


# -- what is set ----------------------------------------------------------------------

USES = {"prisma/schema.prisma": 'url = env("DATABASE_URL")', "src/uses.ts": "fetch(process.env.API_URL + process.env.API_BASE)"}
FALLBACK = {"src/api.ts": f'const API = process.env.API_URL || "{LIVE}"'}


@pytest.mark.parametrize("file", [".env", ".env.local", ".env.development"])
def test_a_variable_that_a_file_sets_to_a_local_address_gives_no_message(tmp_path: Path, file: str) -> None:
    assert _said(_project(tmp_path, {**FALLBACK, file: "API_URL=http://localhost:8787\n"})) == []


def test_an_empty_variable_is_not_set(tmp_path: Path) -> None:
    assert len(_said(_project(tmp_path, {**FALLBACK, ".env.local": "API_URL=\n"}))) == 1


def test_the_projects_own_choice_and_an_exported_variable_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = _project(tmp_path, FALLBACK)
    assert _said(folder, AppSettings(env={"API_URL": "http://localhost:1"})) == []
    assert _said(folder, AppSettings(env={"API_URL": LIVE})) == []  # written there for the checks: it is meant
    assert _said(folder, AppSettings(services=[ServiceSettings(name="api", start="x", port=8787, env={"API_URL": "http://localhost:1"})])) == []
    monkeypatch.setenv("API_URL", "http://localhost:1")
    assert _said(folder) == []
    monkeypatch.setenv("API_URL", f"{LIVE}/v2")
    assert _said(folder) == [f"API_URL is set to a server at {HOST} in the environment"]


def test_an_address_in_a_file_the_app_loads_is_named_without_its_value(tmp_path: Path) -> None:
    files = {**USES, ".env.local": f"API_URL=https://acme:{SECRET}@{HOST}/v1?key={SECRET}\nDATABASE_URL=postgres://app:{SECRET}@db.acme.dev:5432/app\nNOTE=x\n"}
    said = _said(_project(tmp_path, files))
    assert said == [f"API_URL is set to a server at {HOST} in .env.local", "DATABASE_URL is set to a server at db.acme.dev in .env.local"]


def test_a_variable_that_nothing_in_the_project_names_is_left_over_from_before(tmp_path: Path) -> None:
    """Seen in a real project: `.env.local` still had the address of a service the app had left."""
    files = {".env.local": f"API_URL={LIVE}\n", "src/api.ts": "export {}", "README.md": "API_URL", ".env.example": "API_URL=", "tests/a.ts": "API_URL"}
    folder = _project(tmp_path, files)
    assert _said(folder) == []
    (folder / "src" / "api.ts").write_text("fetch(process.env.API_URL)", encoding="utf-8")
    assert _said(folder) == [f"API_URL is set to a server at {HOST} in .env.local"]


@pytest.mark.parametrize(
    "name, value",
    [
        ("DATABASE_URL", f"postgresql://app:pw@{HOST}:5432/shop"),  # Rails, and `env.db()` of django-environ
        ("MONGO_URI", f"mongodb+srv://app:pw@{HOST}/shop"),
        ("UPSTASH_REDIS_REST_URL", LIVE),  # `Redis.fromEnv()`
        ("KV_REST_API_URL", LIVE),  # `import { kv } from "@vercel/kv"`
    ],
)
def test_a_store_a_library_reads_by_itself_is_named_though_no_code_names_it(tmp_path: Path, name: str, value: str) -> None:
    folder = _project(tmp_path, {".env": f"{name}={value}\n", "src/app.ts": "export {}"})
    assert _said(folder) == [f"{name} is set to a server at {HOST} in .env"]


def test_a_reset_that_reads_env_alone_can_work_on_another_database_than_the_app(tmp_path: Path) -> None:
    """The app reads `.env.local` first, Prisma's command line and `dotenv/config` do not read it at all."""
    folder = _project(tmp_path, {**USES, ".env": f"DATABASE_URL=postgres://app:pw@{HOST}/shop\n", ".env.local": "DATABASE_URL=postgres://localhost/shop\n"})
    assert _said(folder) == []
    said = f"DATABASE_URL is set to a server at {HOST} in .env, which the reset may read"
    assert _said(folder, AppSettings(reset="npx prisma migrate reset --force")) == [said]
    assert _said(folder, AppSettings(data={"empty": "npm run db:empty"})) == [said]
    assert _said(folder, AppSettings(reset="x", env={"DATABASE_URL": "postgres://localhost/shop"})) == []


def test_pass_env_makes_the_value_of_env_win_over_the_other_files(tmp_path: Path) -> None:
    folder = _project(tmp_path, {**USES, ".env": f"API_URL={LIVE}\n", ".env.local": "API_URL=http://localhost:1\n"})
    load_project_env(folder)
    assert _said(folder) == []
    assert _said(folder, AppSettings(pass_env=True)) == [f"API_URL is set to a server at {HOST} in .env"]


def test_a_longer_name_in_the_code_is_another_variable(tmp_path: Path) -> None:
    folder = _project(tmp_path, {".env": f"API_URL={LIVE}\n", "src/app.ts": "fetch(process.env.NEXT_PUBLIC_API_URL)"})
    assert _said(folder) == []


def test_an_app_next_door_in_a_monorepo_has_files_of_its_own(tmp_path: Path) -> None:
    code = f'const API = process.env.API_URL || "{LIVE}"'
    files = {"apps/web/api.ts": code, "apps/admin/api.ts": code, "apps/admin/.env.local": "API_URL=http://localhost:1\n"}
    assert _said(_project(tmp_path, files)) == [f"API_URL is not set, so the app uses the server at {HOST} (apps/web/api.ts:1)"]


def test_the_file_the_app_reads_first_decides(tmp_path: Path) -> None:
    files = {**USES, ".env": f"API_URL={LIVE}\n", ".env.local": "API_URL=http://localhost:8787\n", ".env.production": f"DATABASE_URL={LIVE}\n", ".env.example": f"API_BASE={LIVE}\n"}
    assert _said(_project(tmp_path, files)) == []


@pytest.mark.parametrize(
    "value",
    ["postgres://app:pw@localhost:5432/app", "postgres:///app", "file:./dev.db", "http://127.0.0.1:1", "mongodb://db:27017,db2:27017/app", "not an address", "https://o1.ingest.sentry.io/1"],
)
def test_a_local_or_shared_address_in_a_file_gives_no_message(tmp_path: Path, value: str) -> None:
    assert _said(_project(tmp_path, {**USES, ".env": f"DATABASE_URL={value}\n"})) == []


def test_a_host_the_project_says_is_meant_is_not_named(tmp_path: Path) -> None:
    folder = _project(tmp_path, {**FALLBACK, "contexer.toml": f'[app]\nallow_hosts = ["{HOST.upper()}"]\n', **USES, ".env": f"API_BASE={LIVE}\n"})
    assert _said(folder, load_project_config(folder).app) == []
    (folder / "contexer.toml").write_text(f'[app]\nallow_hosts = ["{LIVE}"]\n', encoding="utf-8")
    with pytest.raises(ProjectConfigError, match="only the host"):
        load_project_config(folder)


# -- what the commands say ------------------------------------------------------------

CONTRACT = {
    "id": "heading",
    "goal": "The heading is there",
    "criteria": [{"id": "h", "description": "heading", "check": {"steps": [], "expect": [{"kind": "visible", "target": {"text": "hi"}}]}}],
}


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """The addresses a command opened the app at; the app itself never starts."""
    seen: list[str | None] = []

    @contextmanager
    def open_app(_project: Any, url: str | None = None, **_kwargs: Any) -> Iterator[Any]:
        seen.append(url)
        raise AppStartError("the app was asked for")
        yield

    for module in (gate_cli, run_cli, test_cli):
        monkeypatch.setattr(module, "open_app", open_app)
    monkeypatch.setattr(gate_cli, "compiler_llm", lambda *_a, **_k: None)
    monkeypatch.setattr(test_cli, "build_model", lambda *_a, **_k: ScriptedChatModel(script=[]))  # never asked
    return seen


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = _project(tmp_path / "app", {"index.html": "<h1>hi</h1>", **FALLBACK})
    (root / ".contexer" / "contracts").mkdir(parents=True)
    (root / ".contexer" / "contracts" / "heading.json").write_text(json.dumps(CONTRACT), encoding="utf-8")
    ContractStore(root).approve("heading", "tester")
    return root


def _call(project: Path, *args: str, typed: str | None = None) -> tuple[int, str]:
    result = CliRunner().invoke(app, [*args, "--dir", str(project)], env={"COLUMNS": "300"}, input=typed)
    return result.exit_code, " ".join(re.sub(r"\x1b\[[0-9;]*m", "", result.output).split())


@pytest.mark.parametrize("command", ["doctor", "init"])
def test_doctor_and_init_name_the_variable_the_host_and_the_file(project: Path, command: str) -> None:
    _, out = _call(project, command)
    assert "API_URL is not set" in out and HOST in out and "src/api.ts:1" in out and "allow_hosts" in out
    assert "et API_URL to a server on this computer" in out  # Set, or set: and the name as it is written


@pytest.mark.parametrize("command", [("doctor",), ("init",), ("verify", "--all")], ids=lambda c: c[0])
def test_a_folder_in_brackets_and_the_table_of_the_setting_are_shown(project: Path, opened: list[str | None], command: tuple[str, ...]) -> None:
    """Next.js names a folder ``[slug]``, which the terminal's own markup would swallow like ``[app]``."""
    (project / "src" / "api.ts").rename(project / "src" / "old.txt")
    _project(project, {"app/[slug]/api.ts": FALLBACK["src/api.ts"]})
    _, out = _call(project, *command)
    assert "app/[slug]/api.ts:1" in out and "under [app] in contexer.toml" in out


def test_a_command_reads_env_before_it_looks(project: Path, opened: list[str | None]) -> None:
    """With ``pass_env`` the value of ``.env`` wins over ``.env.local``, so it has to be known."""
    (project / "src" / "api.ts").write_text(USES["src/uses.ts"], encoding="utf-8")
    _project(project, {".env": f"API_URL={LIVE}\n", ".env.local": "API_URL=http://localhost:1\n", "contexer.toml": "[app]\npass_env = true\n"})
    _, out = _call(project, "verify", "--all")
    assert f"API_URL is set to a server at {HOST} in .env" in out


@pytest.mark.parametrize("command", [("verify", "--all"), ("replay",), ("test", "Users can add a task"), ("run", "--contract", "heading"), ("contract", "draft", "Users can add a task")], ids=lambda c: c[0])
def test_a_person_is_asked_before_the_app_is_started(
    project: Path, opened: list[str | None], monkeypatch: pytest.MonkeyPatch, command: tuple[str, ...], fake_llm: Any
) -> None:
    monkeypatch.setattr("contexer.cli.gate_cli.compiler_llm", lambda *_a, **_k: fake_llm())  # `contract draft` needs one, and stops before it asks
    for module in ("test_cli", "run_cli"):
        monkeypatch.setattr(f"contexer.cli.{module}.is_interactive", lambda: True)
    if command[0] == "run":
        turns = project.parent / "turns.json"
        turns.write_text(json.dumps([{"app.js": ""}]), encoding="utf-8")
        command = (*command, "--agent", "scripted", "--model", str(turns))
    code, out = _call(project, *command, typed="\n")
    assert code == 2 and opened == [], out
    assert "API_URL is not set" in out and HOST in out and "Go on" in out and "allow_hosts" in out


def test_with_nobody_there_it_is_a_warning_and_stands_in_the_report(project: Path, opened: list[str | None]) -> None:
    _, out = _call(project, "verify", "--all")
    assert opened == [None] and "API_URL is not set" in out and "Go on" not in out
    result = json.loads(next((project / ".contexer" / "runs").glob("*/result.json")).read_text(encoding="utf-8"))
    assert any("API_URL is not set" in caveat and HOST in caveat for caveat in result["decision"]["caveats"])
    report = next((project / ".contexer" / "runs").glob("*/report.html")).read_text(encoding="utf-8")
    assert HOST in report


@pytest.mark.parametrize("command", [("verify", "--all"), ("replay",), ("test", "Users can add a task")], ids=lambda c: c[0])
def test_with_json_nobody_is_asked_and_stdout_stays_json(
    project: Path, opened: list[str | None], monkeypatch: pytest.MonkeyPatch, command: tuple[str, ...]
) -> None:
    monkeypatch.setattr("contexer.cli.test_cli.is_interactive", lambda: True)
    result = CliRunner().invoke(app, [*command, "--json", "--dir", str(project)], env={"COLUMNS": "300"}, input="\n")
    assert opened == [None] and "Go on" not in result.output and "API_URL is not set" in result.stderr
    assert HOST in json.dumps(json.loads(result.stdout))  # in what the program that asked reads


def test_the_result_and_the_report_of_a_test_say_it(project: Path, opened: list[str | None]) -> None:
    _call(project, "test", "Users can add a task")
    [report] = (project / ".contexer" / "runs").glob("*/report.html")
    assert "API_URL is not set" in report.read_text(encoding="utf-8")


def test_a_run_whose_output_is_json_says_it_on_stderr_before_it_begins(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_cli, "execute_graph", lambda *a, **k: (_ for _ in ()).throw(SystemExit(0)))
    turns = project.parent / "turns.json"
    turns.write_text(json.dumps([{"app.js": ""}]), encoding="utf-8")
    args = ["run", "--contract", "heading", "--yes", "--json", "--agent", "scripted", "--model", str(turns), "--dir", str(project)]
    result = CliRunner().invoke(app, args, env={"COLUMNS": "300"})
    assert "API_URL is not set" in result.stderr and "API_URL" not in result.stdout


def test_look_says_it_and_asks_nothing(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("contexer.cli.look_cli.open_app", lambda *_a, **_k: (_ for _ in ()).throw(AppStartError("the app was asked for")))
    _, out = _call(project, "look")
    assert "API_URL is not set" in out and "the app was asked for" in out


@pytest.mark.parametrize("dry", [True, False])
def test_deslop_asks_before_it_starts_the_app_and_a_list_alone_only_says_it(project: Path, monkeypatch: pytest.MonkeyPatch, dry: bool) -> None:
    """Its checks act on the app like those of a run. A list only opens pages, like ``contexer look``."""
    opened: list[int] = []

    def open_app(*_a: Any, **_k: Any) -> Any:
        opened.append(1)
        raise AppStartError("the app was asked for")

    monkeypatch.setattr("contexer.cli.look_cli.open_app", open_app)
    monkeypatch.setattr("contexer.cli.deslop_cli.is_interactive", lambda: True)
    turns = project.parent / "turns.json"
    turns.write_text(json.dumps([{"app.js": ""}]), encoding="utf-8")
    code, out = _call(project, "deslop", "--style", "own", *(["--dry-run"] if dry else ["--agent", "scripted", "--model", str(turns)]), typed="\n")
    assert "API_URL is not set" in out and HOST in out and "allow_hosts" in out, out
    assert (bool(opened), "Go on" in out) == (dry, not dry), out
    assert dry or code == 2


def test_a_deslop_nobody_is_asked_about_keeps_it_for_its_report(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kept: list[Any] = []

    def read_the_app(*_a: Any, **_k: Any) -> Any:
        raise SystemExit(0)

    monkeypatch.setattr("contexer.cli.deslop_cli._read_the_app", read_the_app)
    prepare = run_cli.prepare
    monkeypatch.setattr("contexer.cli.deslop_cli.prepare", lambda *a, **k: kept.append(prepare(*a, **k)) or kept[-1])
    turns = project.parent / "turns.json"
    turns.write_text(json.dumps([{"app.js": ""}]), encoding="utf-8")
    result = CliRunner().invoke(app, ["deslop", "--style", "own", "--yes", "--json", "--agent", "scripted", "--model", str(turns), "--dir", str(project)], env={"COLUMNS": "300"})
    assert "API_URL is not set" in result.stderr and "API_URL" not in result.stdout, result.output
    [line] = kept[0].settings.live_servers
    assert "API_URL is not set" in line and HOST in line


def test_a_draft_for_an_issue_says_it_on_the_issue(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """It tries steps on the app that nobody has approved."""
    posted: list[str] = []

    class Client:
        def comment(self, _number: int, body: str) -> dict[str, Any]:
            posted.append(body)
            return {"id": 1, "html_url": "x"}

        def edit_comment(self, _id: int, body: str) -> None:
            posted.append(body)

    @contextmanager
    def client(*_a: Any) -> Iterator[Client]:
        yield Client()

    def open_app(*_a: Any, **_k: Any) -> Any:
        raise AppStartError("the app was asked for")

    monkeypatch.setattr(issue_cli, "_client", client)
    monkeypatch.setattr(issue_cli, "_issue", lambda *_a: {"number": 5, "title": "Add a due date", "body": "A task can have a due date."})
    monkeypatch.setattr(issue_cli, "compiler_llm", lambda *_a, **_k: None)
    monkeypatch.setattr(run_cli, "crew_model", lambda *_a, **_k: None)
    for module in (run_cli, issue_cli):
        monkeypatch.setattr(module, "open_app", open_app)
    draft = issue_cli._draft

    def of_another_page(*args: Any) -> Any:
        args[-1].append(SimpleNamespace(warning="These checks were not made from /settings."))
        return draft(*args)

    monkeypatch.setattr(issue_cli, "_draft", of_another_page)
    _, out = _call(project, "issue", "draft", "5")
    assert "API_URL is not set" in out and "Go on" not in out
    assert "API_URL is not set" in posted[-1] and HOST in posted[-1]
    # A long note is cut at its end, and this one says that the checks are of another page.
    assert 0 < posted[-1].index("not made from /settings") < posted[-1].index("API_URL is not set")


def test_a_build_for_an_issue_keeps_it_for_its_report(github: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    fake, root = github
    _project(root, FALLBACK)
    git(root, "add", "-A")
    git(root, "commit", "--quiet", "-m", "an api")
    _post_draft(fake)
    turns = tmp_path / "turns.json"
    turns.write_text(json.dumps([{"app.js": ""}]), encoding="utf-8")
    seen: list[Any] = []
    monkeypatch.setattr(issue_cli, "execute_graph", lambda *a, **_k: seen.append(a[4]) or (_ for _ in ()).throw(SystemExit(0)))
    _, out = _call(root, "issue", "build", "7", "--by", "alice", "--agent", "scripted", "--model", str(turns))
    assert seen and HOST in seen[0].live_servers[0] and "Go on" not in out, out


def test_a_host_that_stands_only_in_an_environment_file_is_not_in_the_report(tmp_path: Path) -> None:
    """The report's lines go into a pull request, and who reads that need not know where the database is."""
    servers = live_servers(_project(tmp_path, {".env": f"DATABASE_URL=postgres://app:pw@{HOST}/shop\n", **FALLBACK}), AppSettings())
    [database] = [line for line in said_in_a_report(servers) if "DATABASE_URL" in line]
    [fallback] = [line for line in said_in_a_report(servers) if "API_URL" in line]
    assert ".env" in database and HOST not in database
    assert HOST in fallback  # it stands in the code


@pytest.mark.anyio
async def test_a_replay_an_agent_asked_for_says_it_in_its_report(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stop hook and the MCP server ask nobody, so what they leave behind says it."""

    def open_app(*_a: Any, **_k: Any) -> Any:
        raise AppStartError("no app here")

    monkeypatch.setattr(replaying, "open_app", open_app)
    result = await replaying.replay(project, ContractStore(project).list(), fast_runner())
    assert any("API_URL is not set" in caveat for caveat in result.decision.caveats)
    assert "API_URL is not set" in replaying.verdict(result, then="")  # what the session shows


@pytest.mark.parametrize("told", [None, lambda _text: None], ids=["told nothing while it works", "told"])
def test_the_stop_hook_says_it_when_the_checks_pass(project: Path, monkeypatch: pytest.MonkeyPatch, told: Any) -> None:
    """Nobody opens the report of a pass, and each replay writes to that server."""
    [server] = live_servers(project, AppSettings())
    caveats = [*said_in_a_report([server]), "Another caveat."]

    async def passes(_project: Path, _approved: Any, _runner: Any, on_note: Any = None) -> Any:
        if on_note is not None:
            on_note(SimpleNamespace(kind="start", checks=1))
        return SimpleNamespace(decision=SimpleNamespace(outcome="pass", caveats=caveats), install_problem="", browser=None, run_dir="")

    monkeypatch.setattr(stop_hook, "replay", passes)
    answer = stop_hook._decide(project, ContractStore(project).list(), {}, "one", 3, lambda: None, told)  # type: ignore[arg-type, return-value]
    assert not answer.block and caveats[0] in answer.message and "passed" in answer.message
    assert "Another caveat" not in answer.message


@pytest.mark.anyio
@pytest.mark.parametrize("ends", ["succeeded", "failed_checks"])
async def test_what_a_run_ends_with_says_it_too(tmp_path: Path, ends: str) -> None:
    project = copy_todo(tmp_path)
    said = "The checks run on an app that uses a server outside this computer: API_URL."
    agent = RecordingAgent([{"app.js": GOOD_JS if ends == "succeeded" else "broken("}])
    controller = GraphController(project, agent, RunSettings(max_repair_rounds=0, live_servers=[said]), runner=fast_runner())
    outcome = await controller.run(contract(project))
    assert outcome.terminal == ends
    assert (said in outcome.caveats) if ends == "succeeded" else (said in outcome.reason)


def test_an_app_at_a_url_is_the_persons_own_so_nothing_is_asked(project: Path, opened: list[str | None], monkeypatch: pytest.MonkeyPatch) -> None:
    """How it was started is not known: the variable can be set in their terminal."""
    monkeypatch.setattr("contexer.cli.test_cli.is_interactive", lambda: True)
    _, out = _call(project, "verify", "--all", "--url", "http://localhost:3000")
    assert opened == ["http://localhost:3000"] and "Go on" not in out and HOST in out and "if" in out


def test_a_run_keeps_it_for_its_report(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(run_cli, "execute_graph", lambda *a, **k: seen.append(a[4]) or (_ for _ in ()).throw(SystemExit(0)))
    turns = project.parent / "turns.json"
    turns.write_text(json.dumps([{"app.js": ""}]), encoding="utf-8")
    _, out = _call(project, "run", "--contract", "heading", "--yes", "--agent", "scripted", "--model", str(turns))
    assert "API_URL is not set" in out and seen and HOST in seen[0].live_servers[0]
