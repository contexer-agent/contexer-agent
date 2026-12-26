"""The ways a project writes down a server elsewhere, and what only looks like one (#406).

Each case is a form found in public repositories or in a review of the first version.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from contexer.config.project import (
    AppSettings,
    ProjectConfigError,
    ServiceSettings,
    load_project_config,
)
from tests.test_live_server import FALLBACK, HOST, LIVE, USES, _nothing_set, _project, _said

__all__ = ["_nothing_set"]  # the fixture that clears the environment

SUPABASE = "https://abcdefghijklmnopqrst.supabase.co"
DATABASE = "postgres://app:pw@db.acme.dev/shop"


# -- in the code ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("file", "code"),
    [
        ("src/api.ts", f'const API = process.env.API_URL! || "{LIVE}"'),
        ("src/env.ts", f'const schema = z.object({{\n  API_URL: z\n    .string()\n    .min(1, "is needed")\n    .url({{ message: "no" }})\n    .default("{LIVE}"),\n}})'),
        ("src/api.service.ts", f'this.api = this.configService.get<string>("API_URL", "{LIVE}")'),
        ("src/api.service.ts", f'this.api = config.get("API_URL") || "{LIVE}"'),
        ("src/api.ts", f'const DEFAULT_API: string = "{LIVE}"\nconst API = process.env.API_URL || DEFAULT_API'),
        ("src/api.ts", f'class Api {{\n  #base = process.env.API_URL || "{LIVE}"\n}}'),  # a private field, no comment
        ("src/api.ts", f'const files = "src/*"\nconst API = process.env.API_URL || "{LIVE}" /* the api */'),
        ("settings.py", f'class Settings(BaseSettings):\n    api_url: str = "{LIVE}"\n'),
        ("settings.py", f'class Settings(BaseSettings):\n    model_config = SettingsConfigDict(env_prefix="API_")\n    url: str = Field(default="{LIVE}")\n'),
        ("settings.py", f'API = config("API_URL", default="{LIVE}")'),
        ("settings.py", f'API = env.url("API_URL", "{LIVE}")'),
        ("config/app.php", f'$api = getenv("API_URL") ?: "{LIVE}";'),
        ("config/app.php", f'$api = $_ENV["API_URL"] ?? "{LIVE}";'),
        ("config/app.rb", f'api = ENV.fetch("API_URL") {{ "{LIVE}" }}'),
        ("config/app.rb", f'api = ENV["API_URL"].presence || "{LIVE}"'),
    ],
)
def test_a_form_that_stands_for_a_variable_is_read(tmp_path: Path, file: str, code: str) -> None:
    said = _said(_project(tmp_path, {file: code}))
    assert len(said) == 1 and "API_URL is not set" in said[0] and HOST in said[0] and f"{file}:" in said[0], said


@pytest.mark.parametrize("name", [".env", ".env.local"])
def test_a_setting_of_pydantic_takes_its_value_from_a_file(tmp_path: Path, name: str) -> None:
    folder = _project(tmp_path, {"settings.py": f'class Settings(BaseSettings):\n    api_url: str = "{LIVE}"\n', name: "API_URL=http://localhost:1\n"})
    assert _said(folder) == []
    (folder / name).write_text("API_URL=https://other.acme.dev\n", encoding="utf-8")
    assert _said(folder) == [f"API_URL is set to a server at other.acme.dev in {name}"]


@pytest.mark.parametrize(
    ("file", "code"),
    [
        ("src/client.ts", f'const SUPABASE_URL = "{SUPABASE}";\nexport const supabase = createClient(SUPABASE_URL, "key");'),
        ("vite.config.ts", f'export default {{ server: {{ proxy: {{ "/api": {{ target: "{SUPABASE}", changeOrigin: true }} }} }} }}'),
        ("vite.config.js", f"export default {{ server: {{ proxy: {{ '/api': '{SUPABASE}' }} }} }}"),
    ],
)
def test_a_server_that_no_variable_can_change_is_named(tmp_path: Path, file: str, code: str) -> None:
    """Supabase's generated client, and a proxy of the development server, which makes the calls itself."""
    folder = _project(tmp_path, {file: code})
    host = SUPABASE.removeprefix("https://")
    assert _said(folder) == [f"The app uses the server at {host}, which stands in its code ({file}:1)"]
    assert _said(folder, AppSettings(allow_hosts=[host])) == []


def test_a_project_of_supabase_that_a_variable_replaces_is_said_once_or_not_at_all(tmp_path: Path) -> None:
    folder = _project(tmp_path, {"src/client.ts": f'createClient(process.env.API_URL || "{SUPABASE}")'})
    assert len(_said(folder)) == 1 and "API_URL is not set" in _said(folder)[0]
    (folder / ".env.local").write_text("API_URL=http://localhost:54321\n", encoding="utf-8")
    assert _said(folder) == []


@pytest.mark.parametrize(
    ("file", "code"),
    [
        ("src/api.ts", f'const API = import.meta.env.DEV ? "/api" : "{LIVE}"'),  # set in development
        ("src/api.ts", f'const API = local // process.env.API_URL || "{LIVE}"'),
        ("src/Api.tsx", f'<p>{{/* process.env.API_URL || "{LIVE}" */}}</p>'),
        ("src/api.ts", f'/*\nconst API = process.env.API_URL || "{LIVE}"\n*/'),
        ("api.py", f'"""Set it, or\nos.getenv("API_URL", "{LIVE}") is used."""'),
        ("api.py", f'API = LOCAL  # os.getenv("API_URL", "{LIVE}")'),
        (".open-next/server.js", f'const API = process.env.API_URL || "{LIVE}"'),
        ("api/vendor/lib.php", f"env('API_URL', '{LIVE}')"),
        ("env/lib/site-packages/x.py", f'os.getenv("API_URL", "{LIVE}")'),
        ("src/api.ts", 'const API = process.env.API_URL || "https://placeholder.supabase.co"'),
        ("src/api.ts", 'const API = process.env.API_URL || "https://xxxx.supabase.co"'),
        ("src/api.ts", 'const API = process.env.API_URL || "https://acme.openai.azure.com"'),
        ("src/look.ts", f'const target = "{LIVE}"; const all = {{ target: "{LIVE}" }}'),  # `target` of anything but Vite
    ],
)
def test_what_only_looks_like_one_gives_no_message(tmp_path: Path, file: str, code: str) -> None:
    assert _said(_project(tmp_path, {file: code})) == []


@pytest.mark.parametrize(
    "name",
    ["NEXT_PUBLIC_APP_URL", "APP_URL", "FRONTEND_URL", "CLIENT_URL", "VITE_APP_URL", "NEXTAUTH_URL", "NEXT_PUBLIC_BASE_URL", "CORS_ORIGIN", "ALLOWED_ORIGINS", "GOOGLE_REDIRECT_URI"],
)
def test_the_apps_own_address_is_no_server_it_works_on(tmp_path: Path, name: str) -> None:
    """For links in mails, the sitemap and CORS: by far the most common address in public code."""
    assert _said(_project(tmp_path, {"src/a.ts": f'const own = process.env.{name} || "{LIVE}"'})) == []
    assert _said(_project(tmp_path, {"src/a.ts": f"use(process.env.{name})", ".env": f"{name}={LIVE}\n"})) == []


@pytest.mark.parametrize("name", ["WORKER_API_BASE_URL", "SITE_API_URL", "BLOG_API_URL", "LICENSE_SERVER_URL", "ASSET_UPLOAD_URL", "APP_BACKEND_URL", "BASE_URL"])
def test_a_server_whose_name_also_has_such_a_word_is_named(tmp_path: Path, name: str) -> None:
    assert len(_said(_project(tmp_path, {"src/a.ts": f'const api = process.env.{name} || "{LIVE}"'}))) == 1


def test_a_name_in_a_call_behind_the_variable_is_no_variable(tmp_path: Path) -> None:
    said = _said(_project(tmp_path, {"src/a.ts": f'const ws = process.env.API_URL?.replace("http", "ws") || "wss://{HOST}"'}))
    assert said == [f"API_URL is not set, so the app uses the server at {HOST} (src/a.ts:1)"]


# -- what is set ----------------------------------------------------------------------


@pytest.mark.parametrize("name", ["ANALYTICS_DATABASE_URL", "BLOG_DATABASE_URL", "SITE_DATABASE_URL", "STATUS_DB_URL"])
def test_a_database_is_named_whatever_word_its_name_has(tmp_path: Path, name: str) -> None:
    assert _said(_project(tmp_path, {".env": f"{name}={DATABASE}\n"})) == [f"{name} is set to a server at db.acme.dev in .env"]


@pytest.mark.parametrize("name", ["DB_HOST", "PGHOST", "MYSQL_HOST", "POSTGRES_HOST", "SHOP_DB_HOST", "REDIS_HOST"])
def test_a_database_that_is_given_as_a_host_is_named(tmp_path: Path, name: str) -> None:
    folder = _project(tmp_path, {".env": f"{name}=db.acme.dev\n"})
    assert _said(folder) == [f"{name} is set to a server at db.acme.dev in .env"]
    for local in ("127.0.0.1", "localhost", "mysql", "/cloudsql/acme:eu:shop", "db.test"):
        (folder / ".env").write_text(f"{name}={local}\n", encoding="utf-8")
        assert _said(folder) == [], local


def test_an_exported_address_that_no_file_names_counts_when_the_project_does(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """How a job on a CI server gets its database."""
    monkeypatch.setenv("DATABASE_URL", DATABASE)
    folder = _project(tmp_path, {"src/a.ts": "export {}"})
    assert _said(folder) == []  # another project's, or a tool's
    _project(folder, USES)
    assert _said(folder) == ["DATABASE_URL is set to a server at db.acme.dev in the environment"]
    assert _said(folder, AppSettings(env={"DATABASE_URL": "postgres://localhost/shop"})) == []


def test_a_variable_of_a_service_does_not_hide_what_the_app_reads(tmp_path: Path) -> None:
    service = ServiceSettings(name="worker", start="x", port=8787, env={"DATABASE_URL": "postgres://localhost/shop"})
    folder = _project(tmp_path, {**USES, ".env": f"DATABASE_URL={DATABASE}\n"})
    assert _said(folder, AppSettings(services=[service])) == ["DATABASE_URL is set to a server at db.acme.dev in .env"]


@pytest.mark.parametrize("start", ["npm run build && npm start", "vite preview", "npx next start"])
def test_an_app_that_is_started_as_in_production_reads_other_files(tmp_path: Path, start: str) -> None:
    folder = _project(tmp_path, {**USES, ".env.development": "API_URL=http://localhost:1\n", ".env.production": f"API_URL={LIVE}\n"})
    assert _said(folder) == []
    assert _said(folder, AppSettings(start=start)) == [f"API_URL is set to a server at {HOST} in .env.production"]


def test_the_script_that_starts_the_app_can_set_the_variable(tmp_path: Path) -> None:
    scripts = {"dev": "cross-env API_URL=http://localhost:8787 next dev", "test:live": "API_BASE=http://localhost:1 playwright test"}
    code = {**FALLBACK, "src/b.ts": f'use(process.env.API_BASE || "{LIVE}")'}
    folder = _project(tmp_path, {**code, "package.json": json.dumps({"scripts": scripts})})
    assert ["API_BASE is not set" in line for line in _said(folder)] == [True]
    assert ["API_BASE is not set" in line for line in _said(folder, AppSettings(start="npm run dev -- --port 3000"))] == [True]
    assert len(_said(folder, AppSettings(start="npx next dev"))) == 2  # the script is not what starts it
    assert len(_said(folder, AppSettings(start="API_URL=http://localhost:1 npx next dev"))) == 1
    (folder / "package.json").write_text(json.dumps({"scripts": {"dev": f"API_URL={LIVE} next dev"}}), encoding="utf-8")
    assert f"API_URL is set to a server at {HOST} in package.json" in _said(folder)


def test_shared_code_of_a_monorepo_reads_the_files_of_the_app_that_uses_it(tmp_path: Path) -> None:
    code = f'export const API = process.env.API_URL || "{LIVE}"'
    folder = _project(tmp_path, {"packages/api/index.ts": code, "apps/web/.env.local": "API_URL=http://localhost:1\n"})
    assert _said(folder) == []


def test_a_name_that_only_begins_like_it_is_another_variable(tmp_path: Path) -> None:
    folder = _project(tmp_path, {".env": f"API_URL={LIVE}\n", "src/app.ts": "fetch(process.env.API_URL_V2)"})
    assert _said(folder) == []


# -- text nobody checked ----------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        f"postgres://app:pw@db.acme.dev/x?next={DATABASE}",  # a value without a name: the parser takes it for one
        f"[link](https://evil.dev)_URL={DATABASE}",
        f"<b>DATABASE_URL={DATABASE}",
        f"\x1b[31mDATABASE_URL={DATABASE}",
    ],
)
def test_a_name_that_is_no_name_is_not_shown(tmp_path: Path, line: str) -> None:
    assert _said(_project(tmp_path, {".env": f"{line}\nSHOP_DB={DATABASE}\n"})) == ["SHOP_DB is set to a server at db.acme.dev in .env"]


def test_a_host_in_brackets_is_an_address_or_nothing(tmp_path: Path) -> None:
    code = 'a(process.env.API_URL || "https://[a:\x1b[2J]/x"); b(process.env.API_BASE || "https://[2a01:4f8::1]:8080/x")'
    folder = _project(tmp_path, {"a.ts": code})
    assert _said(folder) == ["API_BASE is not set, so the app uses the server at 2a01:4f8::1 (a.ts:1)"]


@pytest.mark.parametrize("unit", ["env", "aEnv", 'env("', "A:z.a(", "process.env.A||b", "process.env.A or ", 'process.env.A||"b://c.d"\n', "/* ", "x: str\n", '"/a": '])
def test_no_file_can_keep_a_command_busy(tmp_path: Path, unit: str) -> None:
    """`init` and `doctor` run no code of a project, so one odd file must not stop them either. It was 15 minutes."""
    folder = _project(tmp_path, {"vite.config.ts": ("//://env BaseSettings\n" + unit * 150_000)[:149_000], "a.py": ("#://env BaseSettings\n" + unit * 150_000)[:149_000]})
    began = time.process_time()
    _said(folder)
    assert time.process_time() - began < 20


# -- what is meant ----------------------------------------------------------------------


def test_what_the_message_proposes_is_accepted(tmp_path: Path) -> None:
    folder = _project(tmp_path, {"contexer.toml": '[app]\nallow_hosts = ["2a01:4f8::1", "*.preview.acme.dev"]\n'})
    settings = load_project_config(folder).app
    _project(folder, {**USES, ".env": "API_URL=http://[2a01:4f8::1]:80/\nDATABASE_URL=postgres://a-1.preview.acme.dev/shop\n"})
    assert _said(folder, settings) == []
    _project(folder, {".env": "DATABASE_URL=postgres://preview.acme.dev/shop\nMONGO_URI=mongodb://notpreview.acme.dev/x\n"})
    assert len(_said(folder, settings)) == 2
    for wrong in ("*", "*.", "a.*.dev", "https://acme.dev", "acme.dev:80", "[::1"):
        (folder / "contexer.toml").write_text(f'[app]\nallow_hosts = ["{wrong}"]\n', encoding="utf-8")
        with pytest.raises(ProjectConfigError, match="only the host"):
            load_project_config(folder)
