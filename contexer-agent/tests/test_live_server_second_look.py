"""Projects made to mislead the search for a live server, from a second review (#406).

``USES``: the app works on the hosted server as it is started, so it has to be named. ``DOES_NOT``: nothing may be said.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from contexer.appserver.fallbacks import named_in
from contexer.config.envfile import before_env
from contexer.config.project import AppSettings
from tests.test_live_server import HOST, LIVE, _nothing_set, _project, _said

__all__ = ["_nothing_set"]  # the fixture that clears the environment

LOCAL = "http://localhost:8787"
NAMES_IT = "export const A = process.env.API_URL"
SUPABASE = "https://abcdefghijklmnopqrst.supabase.co"


def _or_live(name: str = "API_URL") -> str:
    return f'const API = process.env.{name} || "{LIVE}"'


def _scripts(**scripts: str) -> str:
    return json.dumps({"scripts": scripts})


USES = {
    "the origin of an API": ({"a.ts": _or_live("VITE_API_ORIGIN")}, None),
    "the origin of a backend, in .env": ({"a.ts": "process.env.BACKEND_ORIGIN", ".env": f"BACKEND_ORIGIN={LIVE}\n"}, None),
    "one of two names is no server": ({"a.ts": f'const A = process.env.SITE_URL || process.env.API_URL || "{LIVE}"'}, None),
    "CI is not set on a person's computer": ({"a.ts": f"const A = process.env.CI ? '/api' : '{LIVE}'"}, None),
    "SSR is false in the browser": ({"a.ts": f"const A = import.meta.env.SSR ? INTERNAL : '{LIVE}'"}, None),
    "npm start, whose script is next start": (
        {"a.ts": NAMES_IT, ".env.production": f"API_URL={LIVE}\n", "package.json": _scripts(start="next start")}, AppSettings(start="npm start"),
    ),
    "only a script for the built app": (
        {"a.ts": "import.meta.env.VITE_API_URL", ".env.production": f"VITE_API_URL={LIVE}\n", "package.json": _scripts(preview="vite build && vite preview")}, None,
    ),
    "a build of the styles before the development server": (
        {"a.ts": NAMES_IT, ".env.development": f"API_URL={LIVE}\n"}, AppSettings(start="npm run build:css && npm run dev"),
    ),
    "Vite reads the file of the mode last": (
        {"vite.config.ts": "x", "a.ts": "import.meta.env.VITE_API_URL", ".env.development": f"VITE_API_URL={LIVE}\n", ".env.local": f"VITE_API_URL={LOCAL}\n"}, None,
    ),
    "Next.js reads the person's own file last": (
        {"next.config.ts": "x", "a.ts": NAMES_IT, ".env.development": f"API_URL={LOCAL}\n", ".env.local": f"API_URL={LIVE}\n"}, None,
    ),
    "a folder for the server of React Router": ({"app/.server/api.ts": _or_live()}, None),
    "a page about vendors": ({"app/vendor/api.ts": _or_live()}, None),
    "an app in packages, beside one that sets it": (
        {"packages/web/src/api.ts": _or_live(), "packages/web/package.json": _scripts(dev="vite"), "packages/admin/.env.local": f"API_URL={LOCAL}\n"}, None,
    ),
    "shared code of an app that sets nothing": (
        {
            "packages/api/src/index.ts": _or_live(), "apps/web/package.json": _scripts(dev="next dev"),
            "apps/admin/package.json": _scripts(dev="next dev"), "apps/admin/.env.local": f"API_URL={LOCAL}\n",
        },
        AppSettings(start="pnpm --filter web dev"),
    ),
    "a type before the code, on one line": ({"a.js": "/** @type {string} */ " + _or_live()}, None),
    "a word in a text of Ruby": ({"a.rb": f'''puts "GET #{{ENV.fetch('API_URL', '{LIVE}')}}/x"'''}, None),
    "code after a hundred old lines": ({"a.ts": ("// " + _or_live("OLD") + "\n") * 100 + _or_live()}, None),
}  # fmt: skip
DOES_NOT = {
    "in development, in brackets": ({"a.ts": f"const A = (import.meta.env.DEV) ? '/api' : '{LIVE}'"}, None),
    "not in production": ({"a.ts": f"const A = !import.meta.env.PROD ? '/api' : '{LIVE}'"}, None),
    "a build of the styles before the development server": (
        {"a.ts": _or_live(), ".env.development": f"API_URL={LOCAL}\n"}, AppSettings(start="npm run build:css && npm run dev"),
    ),
    "containers that are built first": ({"a.ts": _or_live(), ".env.development": f"API_URL={LOCAL}\n"}, AppSettings(start="docker compose up --build")),
    "Vite reads the file of the mode last": (
        {"vite.config.ts": "x", "a.ts": "import.meta.env.VITE_API_URL", ".env.development": f"VITE_API_URL={LOCAL}\n", ".env.local": f"VITE_API_URL={LIVE}\n"}, None,
    ),
    "a script sets it, in quotes": ({"a.ts": _or_live(), "package.json": _scripts(dev=f'API_URL="{LOCAL}" next dev')}, None),
    "a script sets it with cross-env": ({"a.ts": _or_live(), "package.json": _scripts(dev=f"cross-env API_URL='{LOCAL}' next dev")}, None),
    "start sets it, in quotes": ({"a.ts": _or_live()}, AppSettings(start=f'API_URL="{LOCAL}" npm run dev')),
    "a script starts another, which sets it": (
        {"a.ts": _or_live(), "package.json": _scripts(dev="npm run dev:web", **{"dev:web": f"API_URL={LOCAL} next dev && npm run dev"})}, None,
    ),
    "the script of a filter": ({"a.ts": _or_live(), "package.json": _scripts(dev=f"API_URL={LOCAL} next dev")}, AppSettings(start="pnpm --filter web dev")),
    "every app sets what the shared code uses": (
        {
            "packages/api/src/index.ts": _or_live(), "apps/web/package.json": _scripts(dev="next dev"), "apps/web/.env": f"API_URL={LOCAL}\n",
            "apps/admin/package.json": _scripts(dev="next dev"), "apps/admin/.env.local": f"API_URL={LOCAL}\n",
        },
        None,
    ),
    "start names the app that sets what the shared code uses": (
        {
            "packages/api/src/index.ts": _or_live(), "apps/web/package.json": _scripts(dev="next dev"), "apps/web/.env": f"API_URL={LOCAL}\n",
            "apps/admin/package.json": _scripts(dev="next dev"),
        },
        AppSettings(start="pnpm --filter @acme/web dev"),
    ),
    "a comment over lines in a page of Vue": ({"a.vue": f"<!--\n{_or_live()}\n-->"}, None),
    "an old constant in a comment": ({"a.ts": f'// const DEF = "{LIVE}"\nconst DEF = "{LOCAL}"\nconst A = process.env.API_URL || DEF'}, None),
    "a picture in Supabase's storage": (
        {"a.tsx": f'<img src="{SUPABASE}/storage/v1/object/public/logo.png"/>', ".env.local": f"NEXT_PUBLIC_SUPABASE_URL={LOCAL}\n"}, None,
    ),
    "a field of another class in the file of the settings": (
        {"a.py": f"class Link(BaseModel):\n    partner: str = '{LIVE}'\n\n\nclass Settings(BaseSettings):\n    port: int = 1\n"}, None,
    ),
    "code of a library": ({"api/vendor/lib.php": f'<?php $a = getenv("API_URL") ?: "{LIVE}";', "vendor/a.ts": _or_live()}, None),
    "an origin for CORS": ({"a.ts": _or_live("CORS_ORIGIN") + "\n" + _or_live("ALLOWED_ORIGINS")}, None),
    "a host that everybody shares": ({"a.ts": 'const A = process.env.API_URL || "https://api.stripe.com/v1"'}, None),
}  # fmt: skip


@pytest.mark.parametrize("case", USES)
def test_a_live_server_is_named(tmp_path: Path, case: str) -> None:
    files, settings = USES[case]
    said = _said(_project(tmp_path, files), settings or AppSettings())
    assert len(said) == 1 and HOST in said[0], said


@pytest.mark.parametrize("case", DOES_NOT)
def test_nothing_is_said_of_an_app_that_does_not_use_one(tmp_path: Path, case: str) -> None:
    files, settings = DOES_NOT[case]
    assert _said(_project(tmp_path, files), settings or AppSettings()) == []


def test_a_name_that_only_ends_like_a_shared_host_is_named(tmp_path: Path) -> None:
    said = _said(_project(tmp_path, {"a.ts": 'const A = process.env.API_URL || "https://notstripe.com"'}))
    assert len(said) == 1 and "notstripe.com" in said[0]


@pytest.mark.parametrize("name", ["HTTP_PROXY", "https_proxy", "ALL_PROXY", "NO_PROXY"])
def test_the_proxy_of_a_company_is_no_server_of_the_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setenv(name, "http://proxy.acme-corp.net:8080")
    assert _said(_project(tmp_path, {"Dockerfile": f"FROM node\nARG {name}\n", "a.ts": "1"})) == []


@pytest.mark.parametrize("allowed", [f"{HOST}.", f"*.{HOST.partition('.')[2]}.", HOST.upper()])
def test_a_host_that_is_meant_may_be_written_with_a_dot_at_its_end(tmp_path: Path, allowed: str) -> None:
    assert _said(_project(tmp_path, {"a.ts": _or_live()}), AppSettings(allow_hosts=[allowed])) == []


@pytest.mark.parametrize(
    ("file", "expected"),
    [("vite.config.mts", (".env.local", ".env.development", ".env.development.local")), ("next.config.js", (".env.development", ".env.local", ".env.development.local"))],
)
def test_the_files_are_read_in_the_order_of_the_apps_own_tool(tmp_path: Path, file: str, expected: tuple[str, ...]) -> None:
    (tmp_path / file).write_text("x", encoding="utf-8")
    assert before_env(tmp_path) == expected
    assert before_env(tmp_path, "production") == tuple(name.replace("development", "production") for name in expected)


@pytest.mark.parametrize(
    "bad", [b"[]", b'{"scripts": []}', b'{"scripts": {"dev": 1}}', b"\xff\xfe", b"[" * 100_000], ids=["a list", "no scripts", "a number", "no text", "deep"]
)
def test_an_odd_package_json_or_env_file_stops_nothing(tmp_path: Path, bad: bytes) -> None:
    folder = _project(tmp_path, {"a.ts": _or_live()})
    for name in ("package.json", ".env.local", "b.ts"):
        (folder / name).write_bytes(bad)
    assert len(_said(folder)) == 1


# -- the time it takes ---------------------------------------------------------------


def _seconds(run: object) -> float:
    assert callable(run)
    begun = time.process_time()
    run()
    return time.process_time() - begun


def test_a_long_file_of_fallbacks_takes_no_time(tmp_path: Path) -> None:
    folder = _project(tmp_path, {"a.js": "process.env.A||b;" * 8000, "b.js": "const c='x://y';" + "process.env.A||c;" * 8000})
    assert _seconds(lambda: _said(folder)) < 4


def test_many_names_and_files_take_no_time(tmp_path: Path) -> None:
    folder = _project(tmp_path, {f"src/f{number}.ts": "const value = 1" for number in range(120)})
    names = {f"SOME_LONG_NAME_{number}" for number in range(1500)}
    assert _seconds(lambda: named_in(folder, names)) < 4
